# Third-Party Notices

- **Security redaction pattern reference:** Luhn card-number validation,
  OTP/verification-code masking, and environment secret scrubbing concepts in
  `src/audit/redactor.py` were informed by OpenUltron (`src/ultron/server/ultron_safety.py`),
  licensed under the Apache License, Version 2.0 (Copyright 2026 Nitish,
  derivative of OpenJarvis by The OpenJarvis Authors, Stanford University).

- **NVIDIA Nemotron Voice Agent Blueprint (`v2.4.0`, commit `541130eefcac5a4163c65442c20a1e493e3dad07`):**
  Service catalog function IDs (`services.yaml`), Magpie TTS sample-rate
  constraints (`22050 Hz`), `nemotron_speech_text_transform` text sanitizer
  pattern, and Pipecat pipeline wiring patterns were referenced/adapted from
  `NVIDIA-AI-Blueprints/nemotron-voice-agent`.
  Source code is licensed under the Apache License, Version 2.0
  (Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES).
  Documentation, skills, and assets are dual-licensed under CC-BY-4.0.

- **Pipecat (`pipecat-ai==1.15.0`):**
  Upstream real-time voice framework used for streaming ASR/LLM/TTS pipelines,
  VAD, smart turn detection, context aggregation, latency observation, and
  interruption handling (`https://github.com/pipecat-ai/pipecat`), licensed
  under the BSD 2-Clause License.

- **openWakeWord (`0.4.0`):**
  Local `hey_jarvis_v0.1` wake-word model and inference runtime
  (`https://github.com/dscripka/openWakeWord`), licensed under the Apache
  License, Version 2.0.
