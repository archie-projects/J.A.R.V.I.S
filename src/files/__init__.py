"""Filesystem intelligence with strict boundary, symlink, and sensitive-path protection."""

from .ops import (
    fs_copy,
    fs_delete,
    fs_diff,
    fs_duplicates,
    fs_edit_text,
    fs_list,
    fs_mkdir,
    fs_move,
    fs_read_text,
    fs_search,
    fs_stat,
    fs_write_text,
)
from .policy import FilesystemPolicy, FilesystemPolicyError

__all__ = [
    "FilesystemPolicy",
    "FilesystemPolicyError",
    "fs_copy",
    "fs_delete",
    "fs_diff",
    "fs_duplicates",
    "fs_edit_text",
    "fs_list",
    "fs_mkdir",
    "fs_move",
    "fs_read_text",
    "fs_search",
    "fs_stat",
    "fs_write_text",
]
