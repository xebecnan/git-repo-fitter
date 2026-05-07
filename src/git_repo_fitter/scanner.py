"""
大文件扫描模块

核心功能：检测 git 仓库中「当前版本已删除、只存在于历史中」的大文件。

为什么这样实现：
- 使用 git rev-list --objects --all 获取所有对象引用，这是最全面的扫描方式
- 使用 git cat-file --batch-check 批量获取对象信息，比逐个查询效率高得多
- 与 git ls-tree -r HEAD 对比找差集，精确识别「只存在于历史中」的文件
- 按大小排序后供用户选择，优先处理收益最大的文件
"""

import fnmatch
import subprocess
from pathlib import Path

from typing import Optional

from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn

from .models import FileInfo, ScanConfig, ScanResult

console = Console()


def _run_git(repo_path: Path, args: list[str]) -> subprocess.CompletedProcess:
    """执行 git 命令的通用封装"""
    return subprocess.run(
        ["git"] + args,
        cwd=repo_path,
        capture_output=True,
        text=True,
    )


def _stream_git_command(repo_path: Path, args: list[str]):
    """
    流式执行 git 命令，逐行输出

    为什么用流式处理：
    对于大型仓库，git rev-list 可能需要很长时间。
    使用 Popen 可以边读取边处理，避免长时间等待无响应。
    """
    process = subprocess.Popen(
        ["git"] + args,
        cwd=repo_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    for line in process.stdout:
        yield line.rstrip("\n")
    process.wait()


def _get_all_blobs_with_paths(repo_path: Path, progress_callback=None, before_date: str = None) -> dict[str, tuple[int, str]]:
    """
    获取所有 blob 对象及其大小和路径

    返回: {blob_sha: (size, path)} 的字典

    为什么用 git rev-list --objects --all：
    这会遍历所有分支和标签的所有可达对象，确保不会遗漏任何历史中的文件。
    比只扫描 log 更全面，因为 log 只看一个分支。

    实现原理：
    1. git rev-list --objects --all 输出格式: <sha> <path>(可选)
    2. 将有路径的条目（blob）筛选出来
    3. 用 git cat-file --batch-check 批量获取大小

    Args:
        repo_path: 仓库路径
        progress_callback: 进度回调函数
        before_date: 只扫描此日期之前的提交，格式: YYYY-MM-DD
    """
    # 构建 git rev-list 命令
    rev_list_args = ["rev-list", "--objects"]
    if before_date:
        # --before 参数限制只输出指定日期之前的提交
        rev_list_args.extend(["--before", before_date])
    rev_list_args.append("--all")

    # 步骤1: 流式获取所有对象的引用
    # 使用流式处理避免长时间等待
    blob_paths: dict[str, str] = {}  # sha -> path
    count = 0

    for line in _stream_git_command(repo_path, rev_list_args):
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) == 2:
            sha, path = parts
            blob_paths[sha] = path
            count += 1
            # 每 10000 个对象回调一次进度
            if progress_callback and count % 10000 == 0:
                progress_callback(count)

    if progress_callback:
        progress_callback(count)

    if not blob_paths:
        return {}

    # 步骤2: 批量获取对象类型和大小
    # 通过 stdin 传入 SHA 列表，一次获取所有对象信息
    sha_list = "\n".join(blob_paths.keys())
    result = subprocess.run(
        ["git", "cat-file", "--batch-check=%(objecttype) %(objectsize) %(objectname)"],
        cwd=repo_path,
        capture_output=True,
        text=True,
        input=sha_list,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git cat-file 失败: {result.stderr}")

    # 步骤3: 筛选 blob 对象
    blobs: dict[str, tuple[int, str]] = {}  # sha -> (size, path)
    for line in result.stdout.strip().split("\n"):
        if not line:
            continue
        parts = line.split()
        if len(parts) >= 3 and parts[0] == "blob":
            obj_type, size_str, sha = parts[0], parts[1], parts[2]
            path = blob_paths.get(sha, "")
            if path:  # 只保留有路径信息的 blob
                blobs[sha] = (int(size_str), path)

    return blobs


def _get_current_head_blobs(repo_path: Path) -> set[str]:
    """
    获取当前 HEAD 中引用的所有 blob SHA

    返回: 当前 HEAD 中存在的 blob SHA 集合

    为什么用 git ls-tree -r HEAD：
    这会递归列出 HEAD 指向的树中的所有 blob，
    即「当前版本中存在」的文件。
    """
    result = _run_git(repo_path, ["ls-tree", "-r", "HEAD"])
    if result.returncode != 0:
        # 可能是空仓库
        return set()

    # ls-tree 输出格式: <mode> <type> <sha>\t<path>
    shas = set()
    for line in result.stdout.strip().split("\n"):
        if not line:
            continue
        # 提取 SHA（第三个字段）
        parts = line.split()
        if len(parts) >= 3:
            shas.add(parts[2])

    return shas


def _get_deletion_info(repo_path: Path, file_path: str) -> tuple[Optional[str], Optional[str]]:
    """
    获取文件的删除信息（删除时的提交和日期）

    返回: (commit_sha, date) 或 (None, None)

    为什么需要这个信息：
    在交互式选择时，用户需要知道文件是什么时候被删除的，
    这有助于判断文件是否还有价值保留在历史中。
    """
    # 查找最后一次修改该文件的提交
    result = _run_git(
        repo_path,
        ["log", "--all", "--format=%H %ci", "-1", "--", file_path],
    )
    if result.returncode != 0 or not result.stdout.strip():
        return None, None

    parts = result.stdout.strip().split(None, 1)
    if len(parts) >= 2:
        return parts[0], parts[1]
    return parts[0] if parts else None, None


def _should_exclude(path: str, patterns: list[str] | None) -> bool:
    """
    检查文件路径是否匹配排除模式

    为什么需要排除模式：
    有些文件虽然在历史中且已被删除，但不应该被清理，
    例如 LICENSE 文件、.gitignore 等。
    """
    if not patterns:
        return False
    for pattern in patterns:
        if fnmatch.fnmatch(path, pattern):
            return True
    return False


def scan_deleted_large_files(
    repo_path: Path,
    config: ScanConfig,
) -> ScanResult:
    """
    扫描只存在于历史中的大文件

    核心算法：
    1. 获取所有 blob 对象及其大小和路径
    2. 获取当前 HEAD 中的 blob 集合
    3. 计算差集 = 所有 blob - 当前 HEAD 的 blob
    4. 按大小排序，过滤排除模式
    5. 返回扫描结果

    Args:
        repo_path: 仓库路径
        config: 扫描配置

    Returns:
        ScanResult 包含所有只存在于历史中的大文件信息
    """
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console,
    ) as progress:
        # 阶段1: 获取所有 blob (占总进度的 40%)
        # 使用不确定性进度条，因为我们不知道有多少对象
        scan_task = progress.add_task("[cyan]扫描仓库对象...", total=None)

        def update_scan_progress(count: int):
            date_hint = f"（{config.before_date} 之前）" if config.before_date else ""
            progress.update(scan_task, description=f"[cyan]扫描仓库对象{date_hint}... 已找到 {count:,} 个")

        all_blobs = _get_all_blobs_with_paths(
            repo_path,
            progress_callback=update_scan_progress,
            before_date=config.before_date,
        )
        date_hint = f"（{config.before_date} 之前）" if config.before_date else ""
        progress.update(scan_task, total=100, completed=40, description=f"[green]✓[/green] 找到 {len(all_blobs):,} 个 blob 对象{date_hint}")

        # 阶段2: 获取当前 HEAD 的 blob (占 10%)
        progress.update(scan_task, description="[cyan]分析当前版本...")
        current_blobs = _get_current_head_blobs(repo_path)
        deleted_shas = set(all_blobs.keys()) - current_blobs
        progress.update(scan_task, completed=50, description=f"[green]✓[/green] 发现 {len(deleted_shas):,} 个历史 blob")

        # 阶段3: 构建文件列表 (占 10%)
        progress.update(scan_task, description="[cyan]构建候选文件列表...")
        path_to_info: dict[str, FileInfo] = {}
        for sha in deleted_shas:
            if sha not in all_blobs:
                continue
            size, path = all_blobs[sha]

            if _should_exclude(path, config.exclude_patterns):
                continue

            if config.size_threshold > 0 and size < config.size_threshold:
                continue

            if path in path_to_info:
                if size > path_to_info[path].size:
                    path_to_info[path] = FileInfo(path=path, size=size, blob_sha=sha)
            else:
                path_to_info[path] = FileInfo(path=path, size=size, blob_sha=sha)

        files = sorted(path_to_info.values(), key=lambda f: f.size, reverse=True)
        if config.top_n > 0:
            files = files[: config.top_n]
        progress.update(scan_task, completed=60, description=f"[green]✓[/green] 筛选出 {len(files)} 个候选大文件")

        # 阶段4: 获取删除信息 (占 40%) - 这是最耗时的部分
        if files:
            info_task = progress.add_task(
                "[cyan]获取文件删除信息...",
                total=len(files),
            )
            for i, file_info in enumerate(files):
                commit, date = _get_deletion_info(repo_path, file_info.path)
                file_info.deleted_at_commit = commit
                file_info.deleted_at_date = date
                progress.update(info_task, completed=i + 1)
            progress.update(info_task, description="[green]✓[/green] 删除信息获取完成")

        progress.update(scan_task, completed=100, description="[green]✓[/green] 扫描完成")

    return ScanResult(
        repo_path=repo_path,
        total_blobs=len(all_blobs),
        current_blobs=len(current_blobs),
        deleted_blobs=len(deleted_shas),
        files=files,
    )


def get_repo_size(repo_path: Path) -> int:
    """
    获取仓库占用的磁盘空间（字节）

    通过 du -sh .git 获取 .git 目录的大小。
    这是衡量瘦身效果的最直观指标。
    """
    git_dir = repo_path / ".git"
    if not git_dir.exists():
        return 0

    result = subprocess.run(
        ["du", "-sk", str(git_dir)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return 0

    # du -sk 输出格式: <size_in_kb>\t<path>
    parts = result.stdout.strip().split()
    if parts:
        return int(parts[0]) * 1024  # KB -> Bytes
    return 0
