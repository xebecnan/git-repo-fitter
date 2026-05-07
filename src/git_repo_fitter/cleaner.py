"""
历史清理模块

核心功能：使用 git-filter-repo 从历史中删除指定文件。

为什么使用 git-filter-repo：
- 比传统的 git filter-branch 快得多（通常快 10-100 倍）
- 是 git 官方推荐的历史重写工具
- 支持 Python API，可以更精细地控制
- 自动处理 reflog 和 gc 相关问题

实现原理：
git-filter-repo --invert-paths --path <file>
--invert-paths 表示「删除而不是保留」指定的路径
这样可以精确地只删除我们选定的大文件
"""

import subprocess
from pathlib import Path

from .models import CleanupConfig, CleanupResult
from .scanner import get_repo_size


def _run_git(repo_path: Path, args: list[str]) -> subprocess.CompletedProcess:
    """执行 git 命令的通用封装"""
    return subprocess.run(
        ["git"] + args,
        cwd=repo_path,
        capture_output=True,
        text=True,
    )


def check_git_filter_repo_available() -> bool:
    """
    检查 git-filter-repo 是否可用

    为什么需要检查：
    git-filter-repo 是外部工具，用户可能没有安装。
    我们需要在运行前检查，给出清晰的安装指引。
    """
    try:
        result = subprocess.run(
            ["git-filter-repo", "--version"],
            capture_output=True,
            text=True,
        )
        return result.returncode == 0
    except FileNotFoundError:
        return False


def get_install_instructions() -> str:
    """返回 git-filter-repo 的安装指引"""
    return """
git-filter-repo 未安装，请先安装：

macOS:
  brew install git-filter-repo

Linux (Debian/Ubuntu):
  apt install git-filter-repo

Linux (Arch):
  pacman -S git-filter-repo

Python pip:
  pip install git-filter-repo

Windows:
  pip install git-filter-repo
  或从 https://github.com/newren/git-filter-repo 下载

安装后请重新运行本工具。
""".strip()


def delete_files_from_history(
    repo_path: Path,
    files: list[str],
    config: CleanupConfig,
    dry_run: bool = False,
) -> CleanupResult:
    """
    使用 git-filter-repo 从历史中删除文件

    Args:
        repo_path: 仓库路径
        files: 要删除的文件路径列表
        config: 清理配置
        dry_run: 是否为预览模式（只显示将要做什么，不实际执行）

    Returns:
        CleanupResult 包含清理结果
    """
    # 检查工具是否可用
    if not check_git_filter_repo_available():
        return CleanupResult(
            success=False,
            error_message=get_install_instructions(),
        )

    if not files:
        return CleanupResult(
            success=False,
            error_message="没有指定要删除的文件",
        )

    # 记录瘦身前大小
    size_before = get_repo_size(repo_path)

    # 构建 git-filter-repo 命令
    # --invert-paths: 删除指定的路径（而不是保留）
    # --force: 跳过一些安全检查（比如在 clone 的仓库中运行）
    cmd = ["git-filter-repo", "--invert-paths", "--force"]

    # 添加要删除的文件路径
    for file_path in files:
        cmd.extend(["--path", file_path])

    # 预览模式
    if dry_run:
        cmd.append("--dry-run")

    try:
        # 执行删除
        result = subprocess.run(
            cmd,
            cwd=repo_path,
            capture_output=True,
            text=True,
        )

        if result.returncode != 0:
            return CleanupResult(
                success=False,
                files_removed=files,
                size_before=size_before,
                error_message=f"git-filter-repo 执行失败:\n{result.stderr}",
            )

        # 执行 git gc（如果配置了）
        if not dry_run and config.auto_gc:
            gc_result = _run_git(repo_path, ["gc"] + config.gc_options.split())
            if gc_result.returncode != 0:
                # gc 失败不影响整体结果，但记录警告
                print(f"警告: git gc 执行失败: {gc_result.stderr}")

        # 记录瘦身后大小
        size_after = get_repo_size(repo_path) if not dry_run else size_before

        return CleanupResult(
            success=True,
            files_removed=files if not dry_run else [],
            size_before=size_before,
            size_after=size_after,
        )

    except Exception as e:
        return CleanupResult(
            success=False,
            files_removed=files,
            size_before=size_before,
            error_message=f"执行过程中发生错误: {str(e)}",
        )


def estimate_space_savings(repo_path: Path, files: list[str]) -> int:
    """
    估算删除文件后能节省的空间

    这是一个粗略估算，实际节省的空间取决于：
    - 文件在不同提交中的版本数
    - 文件是否被其他分支引用
    - git gc 的效果

    返回: 预计节省的字节数
    """
    # 使用 git rev-list 统计所有涉及这些文件的 blob
    total_size = 0

    for file_path in files:
        # 获取该文件在所有提交中的 blob 大小
        result = _run_git(
            repo_path,
            [
                "rev-list",
                "--all",
                "--objects",
                "--",
                file_path,
            ],
        )
        if result.returncode != 0:
            continue

        # 提取 blob SHA
        shas = []
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            sha = line.split()[0]
            shas.append(sha)

        if not shas:
            continue

        # 批量获取 blob 大小
        sha_input = "\n".join(shas)
        cat_result = subprocess.run(
            ["git", "cat-file", "--batch-check=%(objecttype) %(objectsize)"],
            cwd=repo_path,
            capture_output=True,
            text=True,
            input=sha_input,
        )

        if cat_result.returncode != 0:
            continue

        for line in cat_result.stdout.strip().split("\n"):
            parts = line.split()
            if len(parts) >= 2 and parts[0] == "blob":
                total_size += int(parts[1])

    return total_size
