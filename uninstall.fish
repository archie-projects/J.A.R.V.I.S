#!/usr/bin/env fish
# uninstall.fish — Safe, project-scoped uninstaller for J.A.R.V.I.S
#
# Removes ONLY J.A.R.V.I.S-owned isolated tool environments and caches listed
# in install-manifest.txt inside the project root. Never uses sudo, never
# removes system packages, never touches ~/.config/hypr or
# ~/.local/share/uv/python, and preserves user data directories (config/,
# logs/, models/, src/) and documentation.

set -l dry_run 0
set -l auto_yes 0

for arg in $argv
    switch $arg
        case --dry-run -n
            set dry_run 1
        case --yes -y
            set auto_yes 1
        case --help -h
            echo "Usage: fish uninstall.fish [--dry-run|-n] [--yes|-y]"
            echo ""
            echo "Removes only J.A.R.V.I.S-owned isolated environments and download"
            echo "cache listed in install-manifest.txt within this workspace."
            echo ""
            echo "Options:"
            echo "  --dry-run, -n   Show what would be removed without deleting anything"
            echo "  --yes, -y       Skip interactive confirmation prompt"
            echo "  --help, -h      Show this help message"
            exit 0
        case '*'
            echo "Error: Unknown option '$arg'" >&2
            echo "Run with --help for usage." >&2
            exit 2
    end
end

set -l script_dir (realpath (status dirname))
set -l manifest_path "$script_dir/install-manifest.txt"

# Safety guard: ensure this script runs inside the J.A.R.V.I.S project directory
if test (basename "$script_dir") != "J.A.R.V.I.S"
    echo "Error: Expected to run from J.A.R.V.I.S directory, got: $script_dir" >&2
    exit 1
end

if not test -f "$manifest_path"
    echo "Error: Manifest not found: $manifest_path" >&2
    exit 1
end

# Collect strictly project-local removable targets from install-manifest.txt
set -l targets
set -l cache_dirs

while read -l line
    set -l trimmed (string trim -- "$line")
    if test -z "$trimmed"; or string match -q '#*' -- "$trimmed"
        continue
    end

    set -l parts (string split -m 2 '|' -- "$trimmed")
    if test (count $parts) -lt 2
        continue
    end

    set -l kind $parts[1]
    set -l rel_path $parts[2]

    switch $kind
        case project-removable project-cache-contents
            # Reject absolute paths or parent-directory traversal
            if string match -q '/*' -- "$rel_path"; or string match -q '*..*' -- "$rel_path"
                echo "Error: Refusing unsafe manifest path: $rel_path" >&2
                exit 1
            end

            set -l full_path "$script_dir/$rel_path"
            if test "$kind" = "project-removable"
                if test -L "$full_path"; or test -e "$full_path"
                    set -a targets "$full_path"
                end
            else if test -d "$full_path"
                set -a cache_dirs "$full_path"
            end
    end
end < "$manifest_path"

# Expand cache directory contents without deleting the cache directory itself
for cdir in $cache_dirs
    for entry in (command find "$cdir" -mindepth 1 -maxdepth 1)
        if test -L "$entry"; or test -e "$entry"
            set -a targets "$entry"
        end
    end
end

if test (count $targets) -eq 0
    echo "Nothing to remove. J.A.R.V.I.S isolated components are already absent."
    exit 0
end

# Double-check every target resides strictly under script_dir before touching disk
set -l safe_targets
set -l prefix "$script_dir/"
for t in $targets
    # For symlinks, validate parent dir + basename so we inspect the link path,
    # never its target outside the workspace.
    set -l parent_real (realpath (dirname "$t"))
    set -l check_path "$parent_real/"(basename "$t")
    if not string match -q "$prefix*" -- "$check_path"
        echo "Error: Refusing path outside project root: $check_path" >&2
        exit 1
    end
    set -a safe_targets "$check_path"
end

echo "J.A.R.V.I.S uninstall targets (inside $script_dir):"
for t in $safe_targets
    if test -L "$t"
        echo "  [symlink] $t"
    else if test -d "$t"
        echo "  [dir]     $t"
    else
        echo "  [file]    $t"
    end
end

echo ""
echo "Will NOT touch:"
echo "  - System packages (hyprland, grim, busctl, uv, wtype, python, fish)"
echo "  - ~/.config/hypr or any desktop configuration"
echo "  - ~/.local/share/uv/python (pre-existing shared uv Python runtime)"
echo "  - config/, logs/, models/, src/, documentation, or test.txt"

if test $dry_run -eq 1
    echo ""
    echo "[dry-run] No files were deleted."
    exit 0
end

if test $auto_yes -ne 1
    echo ""
    read -l -P "Proceed with removing the items listed above? [y/N] " reply
    if not string match -qi 'y' -- "$reply"
        echo "Aborted. No files were deleted."
        exit 0
    end
end

echo ""
for t in $safe_targets
    if test -L "$t"; or test -f "$t"
        rm -f -- "$t"
        echo "Removed: $t"
    else if test -d "$t"
        rm -rf -- "$t"
        echo "Removed: $t"
    end
end

echo ""
echo "Uninstall complete. Pre-existing system packages and user data were preserved."
