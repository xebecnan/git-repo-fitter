"""
远程仓库检查模块

核心功能：检查本地仓库与远程仓库的同步状态。

为什么需要远程检查：
git-filter-repo 会重写历史，这会导致本地和远程的历史不一致。
如果用户直接 push，会失败；必须使用 force push。
我们需要在瘦身前提醒用户这一点，避免意外情况。
"""

import subprocess
from pathlib import Path

from .models import RemoteStatus, RemoteSyncStatus


def _run_git(repo_path: Path, args: list[str]) -> subprocess.CompletedProcess:
    """执行 git 命令的通用封装"""
    return subprocess.run(
        ["git"] + args,
        cwd=repo_path,
        capture_output=True,
        text=True,
    )


def _get_current_branch(repo_path: Path) -> str | None:
    """获取当前分支名"""
    result = _run_git(repo_path, ["branch", "--show-current"])
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    return None


def _get_remote_name(repo_path: Path, branch: str) -> str | None:
    """获取分支对应的远程仓库名"""
    result = _run_git(repo_path, ["config", "--get", f"branch.{branch}.remote"])
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    return None


def _get_remote_url(repo_path: Path, remote_name: str) -> str | None:
    """获取远程仓库的 URL"""
    result = _run_git(repo_path, ["remote", "get-url", remote_name])
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    return None


def _get_tracking_branch(repo_path: Path, branch: str) -> str | None:
    """获取分支对应的远程追踪分支"""
    result = _run_git(
        repo_path, ["config", "--get", f"branch.{branch}.merge"]
    )
    if result.returncode == 0 and result.stdout.strip():
        # 格式: refs/heads/branch_name
        merge_ref = result.stdout.strip()
        # 提取分支名
        return merge_ref.replace("refs/heads/", "")
    return None


def _get_ahead_behind(repo_path: Path, local_branch: str, remote_branch: str) -> tuple[int, int]:
    """
    获取本地分支相对于远程分支的领先/落后提交数

    返回: (ahead, behind)

    实现原理：
    git rev-list --left-right --count local...remote
    会输出两个数字：本地领先多少，本地落后多少
    """
    result = _run_git(
        repo_path,
        ["rev-list", "--left-right", "--count", f"{local_branch}...{remote_branch}"],
    )
    if result.returncode != 0:
        return 0, 0

    parts = result.stdout.strip().split()
    if len(parts) == 2:
        return int(parts[0]), int(parts[1])
    return 0, 0


def check_remote_status(repo_path: Path) -> RemoteStatus:
    """
    检查远程仓库状态

    检查步骤：
    1. 获取当前分支
    2. 检查是否有远程仓库
    3. 获取远程仓库信息
    4. 比较本地和远程的提交数

    Args:
        repo_path: 仓库路径

    Returns:
        RemoteStatus 包含远程仓库的同步状态
    """
    # 获取当前分支
    branch = _get_current_branch(repo_path)
    if not branch:
        # 可能是 detached HEAD 状态
        return RemoteStatus(has_remote=False)

    # 检查是否有远程仓库
    result = _run_git(repo_path, ["remote"])
    if result.returncode != 0 or not result.stdout.strip():
        return RemoteStatus(has_remote=False)

    # 获取当前分支的远程仓库
    remote_name = _get_remote_name(repo_path, branch)
    if not remote_name:
        # 当前分支没有设置上游分支
        return RemoteStatus(
            has_remote=True,
            branch_name=branch,
        )

    # 获取远程仓库 URL
    remote_url = _get_remote_url(repo_path, remote_name)

    # 获取追踪分支
    tracking_branch = _get_tracking_branch(repo_path, branch)
    if not tracking_branch:
        return RemoteStatus(
            has_remote=True,
            remote_name=remote_name,
            remote_url=remote_url,
            branch_name=branch,
        )

    # 执行 git fetch --dry-run 来更新远程状态信息
    # dry-run 不会实际获取数据，只会检查是否有新数据
    _run_git(repo_path, ["fetch", "--dry-run", remote_name])

    # 获取领先/落后提交数
    remote_ref = f"{remote_name}/{tracking_branch}"
    ahead, behind = _get_ahead_behind(repo_path, branch, remote_ref)

    # 确定同步状态
    if ahead == 0 and behind == 0:
        sync_status = RemoteSyncStatus.SYNCED
    elif ahead > 0 and behind == 0:
        sync_status = RemoteSyncStatus.AHEAD
    elif ahead == 0 and behind > 0:
        sync_status = RemoteSyncStatus.BEHIND
    else:
        sync_status = RemoteSyncStatus.DIVERGED

    return RemoteStatus(
        has_remote=True,
        remote_name=remote_name,
        remote_url=remote_url,
        sync_status=sync_status,
        ahead_count=ahead,
        behind_count=behind,
        branch_name=branch,
    )


def format_remote_warning(status: RemoteStatus) -> str:
    """
    格式化远程状态警告信息

    生成用户友好的警告信息，提醒用户需要注意的事项。
    """
    if not status.has_remote:
        return "✓ 仓库没有配置远程，无需担心同步问题"

    if not status.remote_name:
        return f"⚠ 当前分支 '{status.branch_name}' 没有设置上游分支"

    messages = []

    if status.sync_status == RemoteSyncStatus.SYNCED:
        messages.append("✓ 本地与远程已同步")
    elif status.sync_status == RemoteSyncStatus.AHEAD:
        messages.append(
            f"⚠ 本地领先远程 {status.ahead_count} 个提交\n"
            f"  瘦身后需要: git push --force-with-lease"
        )
    elif status.sync_status == RemoteSyncStatus.BEHIND:
        messages.append(
            f"⚠ 本地落后远程 {status.behind_count} 个提交\n"
            f"  建议先: git pull\n"
            f"  瘦身后需要: git push --force-with-lease"
        )
    elif status.sync_status == RemoteSyncStatus.DIVERGED:
        messages.append(
            f"⚠ 本地与远程已分叉 (领先 {status.ahead_count}, 落后 {status.behind_count})\n"
            f"  瘦身后需要: git push --force-with-lease\n"
            f"  注意：远程的其他协作者可能需要重新 clone 仓库"
        )

    if status.remote_url:
        messages.append(f"  远程: {status.remote_url}")

    return "\n".join(messages)
