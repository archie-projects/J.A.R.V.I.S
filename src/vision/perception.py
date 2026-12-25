"""MultimodalPerceiver combining screenshots, local OCR, AT-SPI UI, and consent-gated VL."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from src.files.policy import FilesystemPolicy, FilesystemPolicyError

from .models import MultimodalObservation, VisionConsentPolicy
from .ocr import run_local_ocr
from .provider import VisionModelAdapter, model_supports_vision


class MultimodalPerceiver:
    """Privacy-first multimodal observer. Never captures continuously or uploads without consent."""

    def __init__(
        self,
        *,
        observer: Any = None,
        consent: VisionConsentPolicy | None = None,
        fs_policy: FilesystemPolicy | None = None,
        cloud_adapter: VisionModelAdapter | None = None,
        conversation_tracker: Any = None,
    ) -> None:
        self.observer = observer
        self.consent = consent or VisionConsentPolicy()
        self.fs_policy = fs_policy or FilesystemPolicy(allowed_roots=[Path.home(), Path("/tmp")])
        self.cloud_adapter = cloud_adapter
        self.conversation_tracker = conversation_tracker

    def observe_image_file(
        self,
        image_path: str | Path,
        *,
        prompt: str = "Describe this image clearly and report any visible errors or UI elements.",
        use_cloud: bool = False,
        explicit_user_consent: bool = False,
    ) -> MultimodalObservation:
        try:
            safe_path = self.fs_policy.resolve_safe(image_path, must_exist=True, reject_symlink=True)
        except FilesystemPolicyError as exc:
            return MultimodalObservation(ok=False, source="image_file", error=str(exc))
        except OSError as exc:
            return MultimodalObservation(ok=False, source="image_file", error=str(exc))

        ocr = run_local_ocr(safe_path)
        notes: list[str] = []
        cloud_desc = ""
        cloud_used = False
        vision_model = ""

        if use_cloud:
            if not self.consent.can_upload_to_cloud(explicit_user_consent=explicit_user_consent):
                notes.append("Cloud vision upload blocked: explicit user consent is not enabled (kept strictly local).")
            elif self.cloud_adapter is None or not model_supports_vision(self.cloud_adapter.model):
                model_name = getattr(self.cloud_adapter, "model", "<none>")
                notes.append(f"Cloud vision unavailable: configured model '{model_name}' does not support image input.")
            else:
                ok_v, desc, err = self.cloud_adapter.describe_image(safe_path, prompt)
                if ok_v:
                    cloud_desc = desc
                    cloud_used = True
                    vision_model = self.cloud_adapter.model
                else:
                    notes.append(f"Cloud vision error: {err}")

        if self.conversation_tracker is not None and (ocr.ok or cloud_desc):
            self.conversation_tracker.record_observation(
                summary=(cloud_desc or ocr.text)[:240],
            )

        return MultimodalObservation(
            ok=bool(ocr.ok or cloud_used),
            source="image_file",
            ocr_text=ocr.text if ocr.ok else "",
            cloud_description=cloud_desc,
            cloud_used=cloud_used,
            vision_model=vision_model,
            width=ocr.width,
            height=ocr.height,
            error=None if (ocr.ok or cloud_used) else ocr.error,
            notes=tuple(notes),
        )

    def observe_screen(
        self,
        *,
        window: str | None = None,
        include_accessibility: bool = True,
        use_cloud: bool = False,
        explicit_user_consent: bool = False,
        prompt: str = "Explain what is shown on this screen, especially any errors or dialogs.",
    ) -> MultimodalObservation:
        if not self.consent.allow_screen_capture_on_request:
            return MultimodalObservation(ok=False, source="screen", error="Screen capture is disabled by privacy policy.")
        if self.observer is None:
            return MultimodalObservation(ok=False, source="screen", error="DesktopObserver is not attached.")

        active_win: dict[str, Any] = {}
        a11y_summary = ""
        notes: list[str] = []

        desk = self.observer.desktop()
        if desk.ok and isinstance(desk.data, dict):
            active_win = dict(desk.data.get("active_window") or desk.data.get("activewindow") or {})

        if include_accessibility:
            ui_res = self.observer.ui(window=window) if window else self.observer.ui()
            if ui_res.ok and ui_res.data:
                a11y_summary = str(ui_res.data)[:3000]
            elif ui_res.error:
                notes.append(f"AT-SPI unavailable: {ui_res.error}")

        with tempfile.TemporaryDirectory(prefix="jarvis-vis-") as td:
            shot_path = Path(td) / "capture.jpg"
            shot = self.observer.screenshot(window=window, out=str(shot_path))
            if not shot.ok or not shot_path.is_file():
                # Still return useful AT-SPI context honestly if screenshot failed!
                return MultimodalObservation(
                    ok=bool(a11y_summary),
                    source="window" if window else "screen",
                    active_window=active_win,
                    accessibility_summary=a11y_summary,
                    error=shot.error or "Screenshot file was not created.",
                    notes=tuple(notes),
                )

            img_obs = self.observe_image_file(
                shot_path,
                prompt=prompt,
                use_cloud=use_cloud,
                explicit_user_consent=explicit_user_consent,
            )
            all_notes = tuple(notes + list(img_obs.notes))
            if self.conversation_tracker is not None:
                title = str(active_win.get("title") or active_win.get("class") or window or "")
                self.conversation_tracker.record_observation(
                    window_title=title,
                    summary=(img_obs.cloud_description or img_obs.ocr_text or a11y_summary)[:240],
                )
            return MultimodalObservation(
                ok=bool(img_obs.ok or a11y_summary),
                source="window" if window else "screen",
                ocr_text=img_obs.ocr_text,
                cloud_description=img_obs.cloud_description,
                cloud_used=img_obs.cloud_used,
                vision_model=img_obs.vision_model,
                active_window=active_win,
                accessibility_summary=a11y_summary,
                width=img_obs.width,
                height=img_obs.height,
                error=img_obs.error if not (img_obs.ok or a11y_summary) else None,
                notes=all_notes,
            )
