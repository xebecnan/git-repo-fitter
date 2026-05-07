# Git 仓库瘦身 CLI 工具设计方案

## 项目概述

**项目名称**: `git-slim`  
**目标**: 查找并删除 Git 仓库中「当前版本已删除、只存在历史中」的大文件，降低仓库占用空间。

---

## 1. 项目结构

```
git-slim/
├── pyproject.toml              # 项目配置、依赖、入口点
├── config.yaml                 # 默认配置文件
├── README.md                   # 使用文档
├── src/
│   └── git_slim/
│       ├── __init__.py         # 版本信息
│       ├── cli.py              # CLI 入口点 (使用 click/typer)
│       ├── config.py           # 配置管理
│       ├── scanner.py          # 扫描历史文件
│       ├── analyzer.py         # 分析大文件
│       ├── filter.py           # git-filter-repo 封装
│       ├── remote.py           # 远程检查
│       ├── backup.py           # 备份策略
│       ├── ui.py               # 交互式 UI (使用 questionary)
│       └── utils.py            # 工具函数
├── tests/
│   ├── __init__.py
│   ├── test_scanner.py
│   └── fixtures/               # 测试用 Git 仓库
└── .github/
    └── workflows/
        └── test.yml            # CI 配置
```

---

## 2. 配置文件设计

### config.yaml

```yaml
# git-slim 配置文件

# 扫描配置
scan:
  # 大文件阈值 (字节)，0 表示不预设阈值，扫描后让用户选择
  size_threshold: 0
  # 排除的路径模式 (glob 格式)
  exclude_patterns:
    - ".git/**"
    - "node_modules/**"
  # 排除的文件扩展名
  exclude_extensions:
    - ".md"
    - ".txt"
  # 最小显示文件数
  min_display_count: 10

# 备份配置
backup:
  # 是否自动备份
  auto_backup: true
  # 备份目录 (支持变量: {repo_name}, {timestamp})
  backup_dir: "~/.git-slim/backups/{repo_name}_{timestamp}"
  # 备份保留数量
  keep_backups: 3

# 安全配置
safety:
  # 预览模式 (默认开启)
  preview_mode: true
  # 远程检查
  remote_check: true
  # 强制推送警告
  force_push_warning: true
  # 工作区清洁检查
  clean_worktree_check: true

# 日志配置
logging:
  # 日志级别: DEBUG, INFO, WARNING, ERROR
  level: INFO
  # 日志文件目录
  log_dir: "~/.git-slim/logs"
  # 日志保留天数
  keep_days: 30

# git-filter-repo 配置
filter:
  # 是否强制执行 (即使在看似不安全的情况下)
  force: false
  # 执行后是否自动 gc
  auto_gc: true
  # gc 参数
  gc_args: "--prune=now --aggressive"
```

---

## 3. 依赖管理

### pyproject.toml

```toml
[build-system]
requires = ["setuptools>=61.0", "wheel"]
build-backend = "setuptools.build_meta"

[project]
name = "git-slim"
version = "0.1.0"
description = "Git repository slimming tool - remove large files from history"
readme = "README.md"
license = {text = "MIT"}
requires-python = ">=3.9"
authors = [
    {name = "Your Name", email = "your@email.com"}
]
keywords = ["git", "repository", "slim", "optimize", "history"]
classifiers = [
    "Development Status :: 4 - Beta",
    "Environment :: Console",
    "Intended Audience :: Developers",
    "License :: OSI Approved :: MIT License",
    "Programming Language :: Python :: 3.9",
    "Programming Language :: Python :: 3.10",
    "Programming Language :: Python :: 3.11",
    "Programming Language :: Python :: 3.12",
]

dependencies = [
    "click>=8.1.0",
    "questionary>=2.0.0",      # 交互式 UI
    "rich>=13.0.0",            # 终端美化输出
    "pyyaml>=6.0",             # 配置解析
    "gitpython>=3.1.0",        # Git 操作封装
]

[project.optional-dependencies]
dev = [
    "pytest>=7.0.0",
    "pytest-cov>=4.0.0",
    "black>=23.0.0",
    "ruff>=0.1.0",
    "mypy>=1.0.0",
]

[project.scripts]
git-slim = "git_slim.cli:main"

[project.urls]
Homepage = "https://github.com/yourname/git-slim"
Repository = "https://github.com/yourname/git-slim"
Issues = "https://github.com/yourname/git-slim/issues"
```

---

## 4. 核心流程设计

### CLI 主入口 (cli.py)

```python
"""
git-slim CLI 入口点
"""
import click
from pathlib import Path
from typing import Optional

from git_slim.config import Config, load_config
from git_slim.scanner import Scanner
from git_slim.analyzer import Analyzer
from git_slim.filter import Filter
from git_slim.remote import RemoteChecker
from git_slim.backup import BackupManager
from git_slim.ui import InteractiveUI
from git_slim.utils import setup_logging, check_git_repo, check_git_filter_repo


@click.group()
@click.version_option()
def main():
    """Git 仓库瘦身工具 - 删除历史中的大文件"""
    pass


@main.command()
@click.option(
    "--config", "-c",
    type=click.Path(exists=True),
    help="配置文件路径"
)
@click.option(
    "--preview", "-p",
    is_flag=True,
    help="预览模式，不实际执行删除"
)
@click.option(
    "--no-backup",
    is_flag=True,
    help="跳过备份"
)
@click.option(
    "--size-threshold", "-s",
    type=int,
    help="大文件阈值 (字节)"
)
@click.argument(
    "repo_path",
    type=click.Path(exists=True),
    default="."
)
def slim(
    repo_path: str,
    config: Optional[str],
    preview: bool,
    no_backup: bool,
    size_threshold: Optional[int]
):
    """
    扫描并清理仓库中的历史大文件
    
    REPO_PATH: Git 仓库路径，默认为当前目录
    """
    # 1. 初始化
    repo_path = Path(repo_path).resolve()
    cfg = load_config(config)
    setup_logging(cfg.logging)
    
    # 覆盖配置
    if preview:
        cfg.safety.preview_mode = True
    if no_backup:
        cfg.backup.auto_backup = False
    if size_threshold:
        cfg.scan.size_threshold = size_threshold
    
    # 2. 环境检查
    if not check_git_repo(repo_path):
        click.secho("错误: 不是有效的 Git 仓库", fg="red")
        raise SystemExit(1)
    
    if not check_git_filter_repo():
        click.secho("错误: 未安装 git-filter-repo，请先安装: pip install git-filter-repo", fg="red")
        raise SystemExit(1)
    
    # 3. 远程检查
    remote_checker = RemoteChecker(repo_path)
    remote_info = remote_checker.check()
    
    if remote_info.has_remote and cfg.safety.remote_check:
        click.secho("\n⚠️  警告: 仓库有远程配置", fg="yellow")
        click.echo(f"  远程地址: {remote_info.remote_url}")
        click.echo(f"  分支追踪: {remote_info.tracking_branches}")
        
        if cfg.safety.force_push_warning:
            click.secho("\n  删除历史文件后需要强制推送 (git push --force)", fg="yellow")
            click.echo("  这会影响所有协作者，请确保团队知晓！")
            
            if not click.confirm("\n是否继续?"):
                click.echo("操作已取消")
                raise SystemExit(0)
    
    # 4. 工作区清洁检查
    if cfg.safety.clean_worktree_check:
        if not remote_checker.is_worktree_clean():
            click.secho("错误: 工作区有未提交的更改", fg="red")
            click.echo("请先提交或暂存更改后再执行瘦身操作")
            raise SystemExit(1)
    
    # 5. 备份
    if cfg.backup.auto_backup and not preview:
        backup_mgr = BackupManager(cfg.backup)
        backup_path = backup_mgr.create_backup(repo_path)
        click.secho(f"\n✓ 已创建备份: {backup_path}", fg="green")
    
    # 6. 扫描历史文件
    click.echo("\n📊 扫描历史文件...")
    scanner = Scanner(repo_path)
    historical_files = scanner.scan_historical_files()
    
    # 7. 分析大文件
    click.echo("📈 分析文件大小...")
    analyzer = Analyzer(repo_path)
    large_files = analyzer.analyze(historical_files, cfg.scan)
    
    if not large_files:
        click.secho("\n✓ 未发现需要清理的大文件", fg="green")
        raise SystemExit(0)
    
    # 8. 交互式选择
    ui = InteractiveUI()
    selected_files = ui.select_files(large_files, cfg)
    
    if not selected_files:
        click.echo("未选择任何文件，操作已取消")
        raise SystemExit(0)
    
    # 9. 预览模式
    if cfg.safety.preview_mode:
        ui.show_preview(repo_path, selected_files)
        click.secho("\n📋 预览模式 - 未实际修改仓库", fg="cyan")
        raise SystemExit(0)
    
    # 10. 确认执行
    ui.show_summary(selected_files)
    if not click.confirm("\n确认执行删除操作?"):
        click.echo("操作已取消")
        raise SystemExit(0)
    
    # 11. 执行过滤
    click.echo("\n🔧 执行历史重写...")
    filter_runner = Filter(repo_path, cfg.filter)
    filter_runner.run(selected_files)
    
    # 12. 清理
    click.echo("🧹 清理仓库...")
    filter_runner.cleanup()
    
    # 13. 显示结果
    click.secho("\n✓ 瘦身完成!", fg="green")
    ui.show_results(repo_path, selected_files)
    
    if remote_info.has_remote:
        click.secho("\n⚠️  后续步骤:", fg="yellow")
        click.echo("  1. 检查仓库是否正常: git log, git status")
        click.echo("  2. 强制推送到远程: git push --force --all")
        click.echo("  3. 通知团队成员重新克隆仓库")


@main.command()
def scan():
    """仅扫描，不执行删除"""
    pass


@main.command()
def config():
    """显示当前配置"""
    pass


if __name__ == "__main__":
    main()
```

---

## 5. 关键实现

### 5.1 扫描历史文件 (scanner.py)

```python
"""
扫描 Git 历史中的文件
"""
import subprocess
from pathlib import Path
from dataclasses import dataclass
from typing import Dict, Set, Optional
from collections import defaultdict


@dataclass
class HistoricalFile:
    """历史文件信息"""
    path: str
    blob_sha: str
    size: int
    # 该文件在哪些提交中存在
    commit_shas: Set[str]
    # 最后一次出现的提交
    last_commit_sha: str
    # 是否在当前版本中存在
    in_current: bool = False


class Scanner:
    """扫描历史文件"""
    
    def __init__(self, repo_path: Path):
        self.repo_path = repo_path
    
    def scan_historical_files(self) -> Dict[str, HistoricalFile]:
        """
        扫描所有历史文件，返回 {path: HistoricalFile} 映射
        
        核心算法:
        1. 获取所有历史 blob 及其路径
        2. 获取当前 HEAD 的所有文件
        3. 标记哪些文件已不在当前版本
        """
        files: Dict[str, HistoricalFile] = {}
        
        # 方法一：使用 git rev-list --all --objects (准确但较慢)
        # 方法二：使用 git verify-pack + git cat-file (更快)
        
        # 这里使用方法一，更准确
        # git rev-list --all --objects 输出格式：
        # <sha> <path> (如果路径存在)
        # <sha> (如果是 commit/tree)
        
        # 获取所有 blob 及其路径
        cmd = ["git", "-C", str(self.repo_path), "rev-list", "--all", "--objects"]
        result = subprocess.run(cmd, capture_output=True, text=True)
        
        blob_to_path: Dict[str, str] = {}
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split(" ", 1)
            sha = parts[0]
            if len(parts) > 1:
                path = parts[1]
                blob_to_path[sha] = path
        
        # 获取每个 blob 的大小
        # 使用 git cat-file --batch-check 批量获取
        blob_shas = list(blob_to_path.keys())
        sizes = self._get_blob_sizes(blob_shas)
        
        # 获取当前 HEAD 的所有文件
        current_files = self._get_current_files()
        
        # 构建 HistoricalFile 对象
        for blob_sha, path in blob_to_path.items():
            size = sizes.get(blob_sha, 0)
            in_current = path in current_files
            
            files[path] = HistoricalFile(
                path=path,
                blob_sha=blob_sha,
                size=size,
                commit_shas=set(),  # 后续填充
                last_commit_sha="",
                in_current=in_current
            )
        
        return files
    
    def _get_blob_sizes(self, blob_shas: list) -> Dict[str, int]:
        """批量获取 blob 大小"""
        if not blob_shas:
            return {}
        
        # git cat-file --batch-check 输出格式:
        # <sha> <type> <size>
        cmd = ["git", "-C", str(self.repo_path), "cat-file", "--batch-check"]
        result = subprocess.run(
            cmd,
            input="\n".join(blob_shas),
            capture_output=True,
            text=True
        )
        
        sizes = {}
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split()
            if len(parts) >= 3 and parts[1] == "blob":
                sha = parts[0]
                size = int(parts[2])
                sizes[sha] = size
        
        return sizes
    
    def _get_current_files(self) -> Set[str]:
        """获取当前 HEAD 的所有文件路径"""
        cmd = ["git", "-C", str(self.repo_path), "ls-tree", "-r", "--name-only", "HEAD"]
        result = subprocess.run(cmd, capture_output=True, text=True)
        return set(result.stdout.strip().split("\n"))
    
    def get_files_only_in_history(self) -> Dict[str, HistoricalFile]:
        """获取只存在于历史中的文件（已从当前版本删除）"""
        all_files = self.scan_historical_files()
        return {k: v for k, v in all_files.items() if not v.in_current}
```

### 5.2 分析大文件 (analyzer.py)

```python
"""
分析大文件
"""
from pathlib import Path
from typing import Dict, List, Optional
from dataclasses import dataclass

from git_slim.scanner import HistoricalFile


@dataclass
class LargeFile:
    """大文件信息"""
    path: str
    size: int
    size_human: str
    blob_sha: str
    saved_space: int  # 预计节省空间


class Analyzer:
    """分析大文件"""
    
    SIZE_UNITS = ["B", "KB", "MB", "GB"]
    
    def __init__(self, repo_path: Path):
        self.repo_path = repo_path
    
    def analyze(
        self, 
        files: Dict[str, HistoricalFile],
        config
    ) -> List[LargeFile]:
        """
        分析并筛选大文件
        
        返回按大小降序排列的大文件列表
        """
        large_files = []
        threshold = config.size_threshold
        
        for path, file_info in files.items():
            # 只处理不在当前版本的文件
            if file_info.in_current:
                continue
            
            # 应用排除规则
            if self._should_exclude(path, config):
                continue
            
            # 应用大小阈值（如果设置了）
            if threshold > 0 and file_info.size < threshold:
                continue
            
            large_files.append(LargeFile(
                path=path,
                size=file_info.size,
                size_human=self._format_size(file_info.size),
                blob_sha=file_info.blob_sha,
                saved_space=file_info.size  # 简化：假设每个 blob 只出现一次
            ))
        
        # 按大小降序排序
        large_files.sort(key=lambda x: x.size, reverse=True)
        
        return large_files
    
    def _should_exclude(self, path: str, config) -> bool:
        """检查是否应该排除该路径"""
        import fnmatch
        
        for pattern in config.exclude_patterns:
            if fnmatch.fnmatch(path, pattern):
                return True
        
        for ext in config.exclude_extensions:
            if path.endswith(ext):
                return True
        
        return False
    
    def _format_size(self, size: int) -> str:
        """格式化文件大小"""
        for unit in self.SIZE_UNITS:
            if size < 1024:
                return f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} TB"
    
    def calculate_total_savings(self, files: List[LargeFile]) -> int:
        """计算总节省空间"""
        return sum(f.size for f in files)
```

### 5.3 交互式 UI (ui.py)

```python
"""
交互式用户界面
"""
import questionary
from questionary import Style
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from typing import List, Optional

from git_slim.analyzer import LargeFile
from git_slim.config import Config


# 自定义样式
custom_style = Style([
    ('qmark', 'fg:cyan bold'),
    ('question', 'fg:white bold'),
    ('answer', 'fg:green bold'),
    ('pointer', 'fg:cyan bold'),
    ('highlighted', 'fg:cyan bold'),
    ('selected', 'fg:green'),
    ('separator', 'fg:gray'),
    ('instruction', 'fg:gray'),
    ('text', 'fg:white'),
])


class InteractiveUI:
    """交互式 UI"""
    
    def __init__(self):
        self.console = Console()
    
    def select_files(
        self, 
        large_files: List[LargeFile],
        config: Config
    ) -> List[LargeFile]:
        """
        让用户选择要删除的文件
        
        显示文件列表，支持多选
        """
        # 显示文件表格
        self._display_file_table(large_files, config)
        
        # 生成选项
        choices = []
        for i, f in enumerate(large_files):
            # 默认选中超过阈值的文件
            default_selected = config.scan.size_threshold > 0 and f.size >= config.scan.size_threshold
            choice = questionary.Choice(
                title=f"{f.path} ({f.size_human})",
                value=i,
                checked=default_selected
            )
            choices.append(choice)
        
        # 交互式选择
        selected_indices = questionary.checkbox(
            "选择要删除的文件 (空格选择，回车确认):",
            choices=choices,
            style=custom_style
        ).ask()
        
        if selected_indices is None:
            return []
        
        return [large_files[i] for i in selected_indices]
    
    def _display_file_table(self, files: List[LargeFile], config: Config):
        """显示文件表格"""
        table = Table(title="历史大文件列表")
        table.add_column("序号", style="cyan", justify="right")
        table.add_column("文件路径", style="white")
        table.add_column("大小", style="yellow", justify="right")
        table.add_column("状态", style="green")
        
        for i, f in enumerate(files, 1):
            status = "已删除" if not f.path.startswith(".") else "历史"
            table.add_row(
                str(i),
                f.path,
                f.size_human,
                status
            )
        
        self.console.print(table)
        
        # 显示总计
        total = sum(f.size for f in files)
        total_human = self._format_size(total)
        self.console.print(f"\n📊 共 {len(files)} 个文件，总计 {total_human}")
    
    def show_preview(self, repo_path, selected_files: List[LargeFile]):
        """显示预览"""
        table = Table(title="预览 - 将要删除的文件")
        table.add_column("文件路径", style="red")
        table.add_column("大小", style="yellow")
        
        for f in selected_files:
            table.add_row(f.path, f.size_human)
        
        self.console.print(table)
        
        total = sum(f.size for f in selected_files)
        self.console.print(f"\n💾 预计节省空间: {self._format_size(total)}")
    
    def show_summary(self, selected_files: List[LargeFile]):
        """显示操作摘要"""
        panel = Panel(
            f"[red]将删除 {len(selected_files)} 个文件[/red]\n"
            f"预计节省空间: [yellow]{self._format_size(sum(f.size for f in selected_files))}[/yellow]",
            title="操作摘要",
            border_style="yellow"
        )
        self.console.print(panel)
    
    def show_results(self, repo_path, selected_files: List[LargeFile]):
        """显示执行结果"""
        # 可以添加仓库大小对比
        self.console.print(f"\n✅ 已从历史中删除 {len(selected_files)} 个文件")
        
    def _format_size(self, size: int) -> str:
        """格式化文件大小"""
        for unit in ["B", "KB", "MB", "GB"]:
            if size < 1024:
                return f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} TB"
```

### 5.4 git-filter-repo 封装 (filter.py)

```python
"""
git-filter-repo 封装
"""
import subprocess
import tempfile
from pathlib import Path
from typing import List
from dataclasses import dataclass

from git_slim.analyzer import LargeFile


@dataclass
class FilterConfig:
    """过滤器配置"""
    force: bool = False
    auto_gc: bool = True
    gc_args: str = "--prune=now --aggressive"


class Filter:
    """git-filter-repo 封装"""
    
    def __init__(self, repo_path: Path, config: FilterConfig):
        self.repo_path = repo_path
        self.config = config
    
    def run(self, files: List[LargeFile]):
        """
        执行 git-filter-repo 删除文件
        
        使用 --invert-paths --paths-from-file 方式
        """
        # 创建临时文件存储要删除的路径
        with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
            for file in files:
                f.write(f"{file.path}\n")
            paths_file = f.name
        
        try:
            # 构建 git filter-repo 命令
            cmd = [
                "git", "-C", str(self.repo_path), "filter-repo",
                "--invert-paths",
                "--paths-from-file", paths_file,
            ]
            
            if self.config.force:
                cmd.append("--force")
            
            # 执行
            result = subprocess.run(cmd, capture_output=True, text=True)
            
            if result.returncode != 0:
                raise RuntimeError(f"git-filter-repo 执行失败: {result.stderr}")
            
            return result.stdout
        finally:
            # 清理临时文件
            Path(paths_file).unlink(missing_ok=True)
    
    def cleanup(self):
        """清理仓库（gc、prune）"""
        if not self.config.auto_gc:
            return
        
        # 执行 git gc
        gc_cmd = ["git", "-C", str(self.repo_path), "gc"]
        gc_cmd.extend(self.config.gc_args.split())
        
        subprocess.run(gc_cmd, capture_output=True)
        
        # 清理 reflog
        subprocess.run(
            ["git", "-C", str(self.repo_path), "reflog", "expire", "--expire=now", "--all"],
            capture_output=True
        )
        
        # 再次 prune
        subprocess.run(
            ["git", "-C", str(self.repo_path), "gc", "--prune=now"],
            capture_output=True
        )
```

### 5.5 远程检查 (remote.py)

```python
"""
远程仓库检查
"""
import subprocess
from pathlib import Path
from dataclasses import dataclass
from typing import List, Optional


@dataclass
class RemoteInfo:
    """远程信息"""
    has_remote: bool
    remote_url: Optional[str]
    tracking_branches: List[str]
    has_diverged: bool


class RemoteChecker:
    """远程仓库检查"""
    
    def __init__(self, repo_path: Path):
        self.repo_path = repo_path
    
    def check(self) -> RemoteInfo:
        """检查远程仓库状态"""
        remote_url = self._get_remote_url()
        tracking = self._get_tracking_branches()
        diverged = self._check_diverged()
        
        return RemoteInfo(
            has_remote=remote_url is not None,
            remote_url=remote_url,
            tracking_branches=tracking,
            has_diverged=diverged
        )
    
    def _get_remote_url(self) -> Optional[str]:
        """获取远程 URL"""
        cmd = ["git", "-C", str(self.repo_path), "remote", "-v"]
        result = subprocess.run(cmd, capture_output=True, text=True)
        
        if result.returncode != 0 or not result.stdout.strip():
            return None
        
        # 获取第一个 remote 的 URL
        first_line = result.stdout.strip().split("\n")[0]
        return first_line.split()[1] if first_line else None
    
    def _get_tracking_branches(self) -> List[str]:
        """获取追踪远程的分支"""
        cmd = ["git", "-C", str(self.repo_path), "branch", "-vv"]
        result = subprocess.run(cmd, capture_output=True, text=True)
        
        tracking = []
        for line in result.stdout.strip().split("\n"):
            if "[" in line and "]" in line:
                # 提取分支名
                branch = line.strip().split()[0].lstrip("* ")
                tracking.append(branch)
        
        return tracking
    
    def _check_diverged(self) -> bool:
        """检查是否与远程分叉"""
        try:
            # 获取当前分支
            cmd = ["git", "-C", str(self.repo_path), "rev-parse", "--abbrev-ref", "HEAD"]
            result = subprocess.run(cmd, capture_output=True, text=True)
            current_branch = result.stdout.strip()
            
            # 检查与远程的差异
            cmd = ["git", "-C", str(self.repo_path), "rev-list", "--left-right", 
                   f"origin/{current_branch}...HEAD"]
            result = subprocess.run(cmd, capture_output=True, text=True)
            
            # 如果有输出，说明有分叉
            return bool(result.stdout.strip())
        except Exception:
            return False
    
    def is_worktree_clean(self) -> bool:
        """检查工作区是否干净"""
        cmd = ["git", "-C", str(self.repo_path), "status", "--porcelain"]
        result = subprocess.run(cmd, capture_output=True, text=True)
        return not bool(result.stdout.strip())
```

### 5.6 备份管理 (backup.py)

```python
"""
备份管理
"""
import shutil
import subprocess
from pathlib import Path
from datetime import datetime
from typing import Optional
from dataclasses import dataclass


@dataclass
class BackupConfig:
    """备份配置"""
    auto_backup: bool = True
    backup_dir: str = "~/.git-slim/backups/{repo_name}_{timestamp}"
    keep_backups: int = 3


class BackupManager:
    """备份管理"""
    
    def __init__(self, config: BackupConfig):
        self.config = config
    
    def create_backup(self, repo_path: Path) -> Path:
        """创建仓库备份（使用 git clone --mirror）"""
        repo_name = repo_path.name
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        
        backup_dir = Path(
            self.config.backup_dir
            .replace("{repo_name}", repo_name)
            .replace("{timestamp}", timestamp)
            .replace("~", str(Path.home()))
        )
        
        # 创建父目录
        backup_dir.parent.mkdir(parents=True, exist_ok=True)
        
        # 使用 git clone --mirror 创建完整备份
        cmd = ["git", "clone", "--mirror", str(repo_path), str(backup_dir)]
        subprocess.run(cmd, capture_output=True, check=True)
        
        # 清理旧备份
        self._cleanup_old_backups(repo_name)
        
        return backup_dir
    
    def _cleanup_old_backups(self, repo_name: str):
        """清理旧备份，保留最新的 N 个"""
        base_dir = Path(self.config.backup_dir)
        base_dir = Path(str(base_dir).replace("~", str(Path.home())))
        base_dir = base_dir.parent
        
        pattern = f"{repo_name}_*"
        backups = sorted(base_dir.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
        
        # 删除超过保留数量的备份
        for backup in backups[self.config.keep_backups:]:
            shutil.rmtree(backup, ignore_errors=True)
    
    def restore_backup(self, backup_path: Path, target_path: Path):
        """从备份恢复仓库"""
        # 删除目标目录
        if target_path.exists():
            shutil.rmtree(target_path)
        
        # 从镜像恢复
        cmd = ["git", "clone", str(backup_path), str(target_path)]
        subprocess.run(cmd, capture_output=True, check=True)
```

---

## 6. 安全考虑

### 6.1 预览模式

```python
# 默认开启预览模式
@click.option("--preview", "-p", is_flag=True, help="预览模式")

# 在执行前显示将要删除的文件
def show_preview(self, repo_path, selected_files):
    """显示预览信息，不实际执行"""
```

### 6.2 备份策略

1. **自动备份**: 默认使用 `git clone --mirror` 创建完整备份
2. **备份位置**: 可配置，默认 `~/.git-slim/backups/`
3. **备份清理**: 保留最近 N 个备份

### 6.3 远程检查

1. **检测远程**: 检查仓库是否有远程配置
2. **警告提示**: 明确告知用户需要强制推送
3. **允许继续**: 不阻止操作，但需要用户确认

### 6.4 日志记录

```python
def setup_logging(config: LoggingConfig):
    """设置日志"""
    import logging
    
    log_dir = Path(config.log_dir.replace("~", str(Path.home())))
    log_dir.mkdir(parents=True, exist_ok=True)
    
    log_file = log_dir / f"git-slim-{datetime.now().strftime('%Y%m%d')}.log"
    
    logging.basicConfig(
        level=getattr(logging, config.level),
        filename=str(log_file),
        format='%(asctime)s - %(levelname)s - %(message)s'
    )
```

---

## 7. 使用示例

### 基本使用

```bash
# 扫描并交互式选择要删除的文件
git-slim slim

# 指定仓库路径
git-slim slim /path/to/repo

# 预览模式
git-slim slim --preview

# 指定配置文件
git-slim slim --config my-config.yaml

# 设置大文件阈值
git-slim slim --size-threshold 10485760  # 10MB
```

### 输出示例

```
$ git-slim slim

⚠️  警告: 仓库有远程配置
  远程地址: git@github.com:user/repo.git
  分支追踪: ['main', 'develop']

  删除历史文件后需要强制推送 (git push --force)
  这会影响所有协作者，请确保团队知晓！

是否继续? [y/N]: y

✓ 已创建备份: ~/.git-slim/backups/repo_20240101_120000

📊 扫描历史文件...
📈 分析文件大小...

┏━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━┳━━━━━━┓
┃ 序号 ┃ 文件路径                   ┃ 大小     ┃ 状态 ┃
┡━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━╇━━━━━━┩
│ 1    │ build/output.tar.gz        │ 156.2 MB │ 已删除│
│ 2    │ data/large_dataset.csv     │ 89.5 MB  │ 已删除│
│ 3    │ videos/demo.mp4            │ 45.3 MB  │ 已删除│
│ ...  │ ...                        │ ...      │ ...   │
└──────┴────────────────────────────┴──────────┴──────┘

📊 共 15 个文件，总计 450.7 MB

选择要删除的文件 (空格选择，回车确认):
❯ ◉ build/output.tar.gz (156.2 MB)
  ◉ data/large_dataset.csv (89.5 MB)
  ◯ videos/demo.mp4 (45.3 MB)

╭─────────────────────────────────────╮
│ 操作摘要                            │
│ 将删除 2 个文件                      │
│ 预计节省空间: 245.7 MB              │
╰─────────────────────────────────────╯

确认执行删除操作? [y/N]: y

🔧 执行历史重写...
🧹 清理仓库...

✓ 瘦身完成!
✅ 已从历史中删除 2 个文件

⚠️  后续步骤:
  1. 检查仓库是否正常: git log, git status
  2. 强制推送到远程: git push --force --all
  3. 通知团队成员重新克隆仓库
```

---

## 8. 后续优化方向

1. **性能优化**: 使用 `git verify-pack` 替代 `git rev-list` 提高大仓库扫描速度
2. **增量模式**: 支持增量扫描，记录上次扫描结果
3. **更多过滤条件**: 支持按文件类型、日期范围等筛选
4. **批量模式**: 支持 CI/CD 中的非交互模式
5. **云备份**: 支持将备份上传到云存储
