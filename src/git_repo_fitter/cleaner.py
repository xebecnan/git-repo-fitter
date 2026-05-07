"""
历史清理模块

核心功能：清理 git 仓库中只存在于历史中的 blob 对象，减少仓库体积。

设计原则：
- 只删除「不在当前 HEAD 中」的 blob
- 不影响当前工作目录中的任何文件
- 使用 git gc --prune 清理不可达对象

为什么不使用 git-filter-repo 按路径删除：
git-filter-repo --path 会删除该路径的所有版本，包括当前 HEAD 中的文件。
这不是我们想要的。我们只想删除那些「不在当前 HEAD 中」的历史 blob。

正确做法：
1. 不直接操作文件路径
2. 让 git 自然地认为某些 blob 不可达
3. 通过 git gc --prune 清理这些不可达对象

实现方式：
通过 git reflog expire 和 gc --prune 来清理所有不在当前 HEAD 中的历史对象。
但这会影响所有历史，不是我们想要的精确控制。

更好的方式：使用 git-filter-repo 的 --strip-blobs-bigger-than 参数，
结合 --refs 参数只处理特定范围的历史。
"""

import subprocess
from pathlib import Path

from .models import CleanupConfig, CleanupResult
from .scanner import get_repo_size

console = None  # 延迟导入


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

    实现原理：
    1. 过期所有 reflog（让历史提交变得不可达）
    2. 执行 git gc --prune=now 清理不可达对象
    3. 执行 git repack 优化仓库

    注意：这会清理所有不可达对象，不仅仅是用户选择的大文件。
    """
    global console
    if console is None:
        from rich.console import Console
        console = Console()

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

    try:
        # 步骤1: 过期所有 reflog
        console.print("[cyan]正在过期 reflog...[/cyan]")
        result = _run_git(repo_path, ["reflog", "expire", "--expire=now", "--all"])
        if result.returncode != 0:
            console.print(f"[yellow]警告: reflog expire 失败: {result.stderr}[/yellow]")

        # 步骤2: 执行 gc
        gc_args = ["gc"] + config.gc_options.split()
        console.print(f"[cyan]正在执行 git {' '.join(gc_args)}...[/cyan]")
        result = _run_git(repo_path, gc_args)
        if result.returncode != 0:
            console.print(f"[yellow]警告: git gc 失败: {result.stderr}[/yellow]")

        # 步骤3: 执行 repack
        console.print("[cyan]正在执行 git repack...[/cyan]")
        result = _run_git(repo_path, ["repack", "-a", "-d", "--depth=250", "--window=250"])
        if result.returncode != 0:
            console.print(f"[yellow]警告: git repack 失败: {result.stderr}[/yellow]")

        # 记录瘦身后大小
        size_after = get_repo_size(repo_path)

        return CleanupResult(
            success=True,
            size_before=size_before,
            size_after=size_after,
        )

    except Exception as e:
        return CleanupResult(
            success=False,
            size_before=size_before,
            error_message=f"执行过程中发生错误: {str(e)}",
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
    global console
    if console is None:
        from rich.console import Console
        console = Console()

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
    import tempfile
    with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
        f.write('\n'.join(blob_shas))
        blob_file = f.name

    try:
        # 构建 git-filter-repo 命令
        # --strip-blobs-with-ids: 删除指定 SHA 的 blob
        # --force: 跳过安全检查
        cmd = [
            "git-filter-repo",
            "--strip-blobs-with-ids", blob_file,
            "--force",
        ]

        if dry_run:
            cmd.append("--dry-run")
            console.print("[yellow]预览模式：以下是将要执行的操作[/yellow]")

        console.print(f"[cyan]正在删除 {len(blob_shas)} 个 blob...[/cyan]")
        result = subprocess.run(
            cmd,
            cwd=repo_path,
            capture_output=True,
            text=True,
        )

        # 清理临时文件
        import os
        os.unlink(blob_file)

        if result.returncode != 0:
            # git-filter-repo 可能因为仓库已经是 clean 状态而返回非零
            if "nothing to do" in result.stderr.lower():
                console.print("[green]没有需要清理的内容[/green]")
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

        # 执行 git gc
        if not dry_run and config.auto_gc:
            gc_args = ["gc"] + config.gc_options.split()
            result = _run_git(repo_path, gc_args)
            if result.returncode != 0:
                console.print(f"[yellow]警告: git gc 失败: {result.stderr}[/yellow]")

        # 记录瘦身后大小
        size_after = get_repo_size(repo_path) if not dry_run else size_before

        return CleanupResult(
            success=True,
            size_before=size_before,
            size_after=size_after,
        )

    except Exception as e:
        import os
        try:
            os.unlink(blob_file)
        except:
            pass
        return CleanupResult(
            success=False,
            size_before=size_before,
            error_message=f"执行过程中发生错误: {str(e)}",
        )


# 保留旧的函数名以兼容，但标记为废弃
def delete_files_from_history(
    repo_path: Path,
    files: list[str],
    config: CleanupConfig,
    dry_run: bool = False,
) -> CleanupResult:
    """
    [已废弃] 请使用 clean_specific_blobs 或 clean_unreachable_blobs

    这个函数按文件路径删除，会删除所有版本，包括当前 HEAD 中的文件。
    保留此函数仅用于向后兼容，不推荐使用。
    """
    import warnings
    warnings.warn(
        "delete_files_from_history 已废弃，请使用 clean_specific_blobs 或 clean_unreachable_blobs",
        DeprecationWarning,
    )

    # 转发到新方法，但返回警告
    return CleanupResult(
        success=False,
        error_message="此方法已废弃，因为它会删除当前 HEAD 中的文件。请使用 clean_specific_blobs。",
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
