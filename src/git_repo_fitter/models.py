"""
数据模型定义

定义项目中使用的核心数据结构。
"""

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional


class RemoteSyncStatus(Enum):
    """远程同步状态"""

    NO_REMOTE = "no_remote"  # 没有远程仓库
    SYNCED = "synced"  # 已同步
    AHEAD = "ahead"  # 本地领先远程
    BEHIND = "behind"  # 本地落后远程
    DIVERGED = "diverged"  # 本地和远程已分叉


class RemoteUnsyncAction(Enum):
    """远程未同步时的操作"""

    WARN = "warn"  # 警告但继续
    ABORT = "abort"  # 中止操作


@dataclass
class RemoteStatus:
    """远程仓库状态"""

    has_remote: bool
    remote_name: Optional[str] = None
    remote_url: Optional[str] = None
    sync_status: RemoteSyncStatus = RemoteSyncStatus.NO_REMOTE
    ahead_count: int = 0  # 本地领先多少提交
    behind_count: int = 0  # 本地落后多少提交
    branch_name: Optional[str] = None


@dataclass
class FileInfo:
    """
    文件信息

    表示一个只存在于历史中的文件的信息。
    这个文件曾经被添加到仓库，但当前 HEAD 中已不存在。
    """

    path: str  # 文件路径
    size: int  # 文件大小（字节）
    blob_sha: str  # blob 对象的 SHA

    # 可选信息（需要额外查询）
    deleted_at_commit: Optional[str] = None  # 删除该文件的提交 SHA
    deleted_at_date: Optional[str] = None  # 删除时间

    @property
    def size_human(self) -> str:
        """返回人类可读的文件大小"""
        size = self.size
        for unit in ["B", "KB", "MB", "GB"]:
            if size < 1024:
                return f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} TB"


@dataclass
class ScanResult:
    """扫描结果"""

    repo_path: Path
    total_blobs: int  # 总 blob 数量
    current_blobs: int  # 当前 HEAD 中的 blob 数量
    deleted_blobs: int  # 只存在于历史中的 blob 数量
    files: list[FileInfo] = field(default_factory=list)

    @property
    def total_size(self) -> int:
        """所有删除文件的总大小"""
        return sum(f.size for f in self.files)


@dataclass
class CleanupResult:
    """清理结果"""

    success: bool
    files_removed: list[str] = field(default_factory=list)
    size_before: int = 0  # 瘦身前仓库大小
    size_after: int = 0  # 瘦身后仓库大小
    error_message: Optional[str] = None

    @property
    def size_saved(self) -> int:
        """节省的空间"""
        return max(0, self.size_before - self.size_after)

    @property
    def size_saved_human(self) -> str:
        """人类可读的节省空间"""
        size = self.size_saved
        for unit in ["B", "KB", "MB", "GB"]:
            if size < 1024:
                return f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} TB"


@dataclass
class ScanConfig:
    """扫描配置"""

    size_threshold: int = 0  # 大文件阈值，0 表示不限制
    top_n: int = 20  # 显示前 N 个文件
    exclude_patterns: list[str] = field(default_factory=list)
    before_date: Optional[str] = None  # 只扫描此日期之前的提交，格式: YYYY-MM-DD


@dataclass
class CleanupConfig:
    """清理配置"""

    auto_gc: bool = True
    gc_options: str = "--prune=now --aggressive"


@dataclass
class OutputConfig:
    """输出配置"""

    log_level: str = "info"
    log_file: str = ".git-repo-fitter.log"
    verbose_report: bool = True


@dataclass
class RepoConfig:
    """仓库配置"""

    path: Path
    check_remote: bool = True
    remote_unsync_action: RemoteUnsyncAction = RemoteUnsyncAction.WARN


@dataclass
class Config:
    """完整配置"""

    repo: RepoConfig
    scan: ScanConfig = field(default_factory=ScanConfig)
    cleanup: CleanupConfig = field(default_factory=CleanupConfig)
    output: OutputConfig = field(default_factory=OutputConfig)

    @classmethod
    def from_dict(cls, data: dict) -> "Config":
        """从字典创建配置对象"""
        repo_data = data.get("repo", {})
        scan_data = data.get("scan", {})
        cleanup_data = data.get("cleanup", {})
        output_data = data.get("output", {})

        # 处理仓库路径
        repo_path = Path(repo_data.get("path", ".")).expanduser().resolve()

        # 处理远程未同步操作
        remote_action_str = repo_data.get("remote_unsync_action", "warn").lower()
        remote_action = RemoteUnsyncAction(remote_action_str)

        return cls(
            repo=RepoConfig(
                path=repo_path,
                check_remote=repo_data.get("check_remote", True),
                remote_unsync_action=remote_action,
            ),
            scan=ScanConfig(
                size_threshold=scan_data.get("size_threshold", 0),
                top_n=scan_data.get("top_n", 20),
                exclude_patterns=scan_data.get("exclude_patterns", []),
                before_date=scan_data.get("before_date"),
            ),
            cleanup=CleanupConfig(
                auto_gc=cleanup_data.get("auto_gc", True),
                gc_options=cleanup_data.get("gc_options", "--prune=now --aggressive"),
            ),
            output=OutputConfig(
                log_level=output_data.get("log_level", "info"),
                log_file=output_data.get("log_file", ".git-repo-fitter.log"),
                verbose_report=output_data.get("verbose_report", True),
            ),
        )
