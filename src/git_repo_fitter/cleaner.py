"""
历史清理模块

核心功能：清理 git 仓库中只存在于历史中的 blob 对象，减少仓库体积。

设计原则：
- 只删除「不在当前 HEAD 中」的 blob
- 不影响当前工作目录中的任何文件
- 显示执行进度

为什么不使用 git-filter-repo 按路径删除：
git-filter-repo --path 会删除该路径的所有版本，包括当前 HEAD 中的文件。
这不是我们想要的。我们只想删除那些「不在当前 HEAD 中」的历史 blob。
"""

import os
import subprocess
import tempfile
from pathlib import Path

from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn

from .models import CleanupConfig, CleanupResult
from .scanner import get_repo_size

console = Console()


def _run_git(repo_path: Path, args: list[str]) -> subprocess.CompletedProcess:
    """执行 git 命令的通用封装"""
    return subprocess.run(
        ["git"] + args,
        cwd=repo_path,
        capture_output=True,
        text=True,
    )


def check_git_filter_repo_available() -> bool:
    """检查 git-filter-repo 是否可用"""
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

pip:
  pip install git-filter-repo
""".strip()


def clean_unreachable_blobs(
    repo_path: Path,
    config: CleanupConfig,
    dry_run: bool = False,
) -> CleanupResult:
    """
    清理所有不可达的 blob 对象

    这个方法不针对特定文件路径，而是清理所有不在当前 HEAD 中的历史对象。
    它是安全的，不会影响当前工作目录中的任何文件。
    """
    # 记录瘦身前大小
    size_before = get_repo_size(repo_path)

    if dry_run:
        console.print("[yellow]预览模式：以下是将要执行的操作[/yellow]")
        console.print("  1. 过期所有 reflog")
        console.print("  2. 执行 git gc --prune=now")
        console.print("  3. 执行 git repack")
        return CleanupResult(
            success=True,
            size_before=size_before,
            size_after=size_before,
        )

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console,
    ) as progress:
        task = progress.add_task("", total=100)

        # 步骤1: 过期所有 reflog (30%)
        progress.update(task, description="[cyan]过期 reflog...", completed=0)
        result = _run_git(repo_path, ["reflog", "expire", "--expire=now", "--all"])
        if result.returncode != 0:
            console.print(f"[yellow]警告: reflog expire 失败: {result.stderr}[/yellow]")
        progress.update(task, description="[green]✓[/green] reflog 已过期", completed=30)

        # 步骤2: 执行 gc (50%)
        gc_args = ["gc"] + config.gc_options.split()
        progress.update(task, description=f"[cyan]执行 git gc...", completed=30)
        result = _run_git(repo_path, gc_args)
        if result.returncode != 0:
            console.print(f"[yellow]警告: git gc 失败: {result.stderr}[/yellow]")
        progress.update(task, description="[green]✓[/green] git gc 完成", completed=80)

        # 步骤3: 执行 repack (20%)
        progress.update(task, description="[cyan]执行 git repack...", completed=80)
        result = _run_git(repo_path, ["repack", "-a", "-d", "--depth=250", "--window=250"])
        if result.returncode != 0:
            console.print(f"[yellow]警告: git repack 失败: {result.stderr}[/yellow]")
        progress.update(task, description="[green]✓[/green] 清理完成", completed=100)

    # 记录瘦身后大小
    size_after = get_repo_size(repo_path)

    return CleanupResult(
        success=True,
        size_before=size_before,
        size_after=size_after,
    )


def clean_specific_blobs(
    repo_path: Path,
    blob_shas: list[str],
    config: CleanupConfig,
    dry_run: bool = False,
) -> CleanupResult:
    """
    使用 git-filter-repo 删除特定的 blob

    这个方法使用 --strip-blobs-with-ids 参数，只删除指定的 blob SHA，
    不会影响同路径下的其他版本。

    Args:
        repo_path: 仓库路径
        blob_shas: 要删除的 blob SHA 列表
        config: 清理配置
        dry_run: 是否为预览模式
    """
    if not check_git_filter_repo_available():
        return CleanupResult(
            success=False,
            error_message=get_install_instructions(),
        )

    if not blob_shas:
        return CleanupResult(
            success=False,
            error_message="没有指定要删除的 blob",
        )

    # 记录瘦身前大小
    size_before = get_repo_size(repo_path)

    # 创建临时文件存储要删除的 blob SHA
    with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
        f.write('\n'.join(blob_shas))
        blob_file = f.name

    try:
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=console,
        ) as progress:
            task = progress.add_task("", total=100)

            # 步骤1: 执行 git-filter-repo (60%)
            cmd = [
                "git-filter-repo",
                "--strip-blobs-with-ids", blob_file,
                "--force",
            ]

            if dry_run:
                cmd.append("--dry-run")
                progress.update(task, description="[yellow]预览模式：git-filter-repo --dry-run[/yellow]", completed=0)
            else:
                progress.update(task, description=f"[cyan]删除 {len(blob_shas)} 个 blob...", completed=0)

            result = subprocess.run(
                cmd,
                cwd=repo_path,
                capture_output=True,
                text=True,
            )

            # 清理临时文件
            os.unlink(blob_file)

            if result.returncode != 0:
                # git-filter-repo 可能因为仓库已经是 clean 状态而返回非零
                if "nothing to do" in result.stderr.lower() or "nothing to do" in result.stdout.lower():
                    progress.update(task, description="[green]✓[/green] 没有需要清理的内容", completed=100)
                    size_after = get_repo_size(repo_path)
                    return CleanupResult(
                        success=True,
                        size_before=size_before,
                        size_after=size_after,
                    )
                return CleanupResult(
                    success=False,
                    size_before=size_before,
                    error_message=f"git-filter-repo 执行失败:\n{result.stderr}",
                )

            progress.update(task, description="[green]✓[/green] blob 删除完成", completed=60)

            # 步骤2: 执行 git gc (40%)
            if not dry_run and config.auto_gc:
                gc_args = ["gc"] + config.gc_options.split()
                progress.update(task, description="[cyan]执行 git gc...", completed=60)
                result = _run_git(repo_path, gc_args)
                if result.returncode != 0:
                    console.print(f"[yellow]警告: git gc 失败: {result.stderr}[/yellow]")
                progress.update(task, description="[green]✓[/green] git gc 完成", completed=100)
            else:
                progress.update(task, description="[green]✓[/green] 清理完成", completed=100)

        # 记录瘦身后大小
        size_after = get_repo_size(repo_path) if not dry_run else size_before

        return CleanupResult(
            success=True,
            size_before=size_before,
            size_after=size_after,
        )

    except Exception as e:
        try:
            os.unlink(blob_file)
        except:
            pass
        return CleanupResult(
            success=False,
            size_before=size_before,
            error_message=f"执行过程中发生错误: {str(e)}",
        )


def estimate_space_savings(repo_path: Path, blob_shas: list[str]) -> int:
    """
    估算删除指定 blob 后能节省的空间

    Args:
        repo_path: 仓库路径
        blob_shas: blob SHA 列表

    Returns:
        预计节省的字节数
    """
    total_size = 0

    for sha in blob_shas:
        result = _run_git(repo_path, ["cat-file", "-s", sha])
        if result.returncode == 0:
            try:
                total_size += int(result.stdout.strip())
            except ValueError:
                continue

    return total_size
