# -*- coding: utf-8 -*-
"""
HypeWatcher - Hyperliquid 鲸鱼持仓监控程序
监控 hyperbot.network/whales 页面的鲸鱼数据
"""
import os
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
# 设置Windows控制台为UTF-8
import sys
if sys.platform == "win32":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

import requests
import time
from datetime import datetime
from typing import Optional
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.layout import Layout
from rich.console import Group
from rich.live import Live
from rich.text import Text
from rich.columns import Columns
from rich import box
from rich.align import Align
from rich.style import Style
from rich.prompt import Prompt
import schedule
import threading

# Windows下强制使用兼容模式
if sys.platform == "win32":
    console = Console(force_terminal=True, force_jupyter=False)
else:
    console = Console()

# ───────────────────────────────────────────
# 配置
# ───────────────────────────────────────────
BASE_URL = "https://hyperbot.network"
HL_API_URL = "https://api.hyperliquid.xyz/info"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://hyperbot.network/whales",
    "device": "web",
}

# 刷新间隔（秒）
DEFAULT_REFRESH_INTERVAL = 30

# ───────────────────────────────────────────
# API 请求封装
# ───────────────────────────────────────────

def fetch_coin_list() -> list[str]:
    """获取 Hyperliquid 支持的所有永续合约币种列表"""
    try:
        resp = requests.post(
            HL_API_URL,
            json={"type": "meta"},
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        coins = [item["name"] for item in data.get("universe", [])]
        return sorted(coins)
    except Exception as e:
        console.print(f"[red]获取币种列表失败: {e}[/red]")
        return ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "ADA", "AVAX", "LINK", "DOT"]


def fetch_long_short(coin: str) -> Optional[dict]:
    """获取指定币种的多空人数"""
    try:
        url = f"{BASE_URL}/api/whales/long-short?coin={coin}"
        resp = requests.get(url, headers=HEADERS, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") == 0:
            return data.get("data", {})
        return None
    except Exception as e:
        console.print(f"[red]获取多空数据失败: {e}[/red]")
        return None


def fetch_open_positions(
    coin: str,
    take: int = 50,
    direction: str = "all",
    top_by: str = "create-time",
) -> Optional[list]:
    """获取鲸鱼持仓列表"""
    try:
        params = {
            "take": take,
            "coin": coin,
            "dir": direction,
            "npnl-side": "all",
            "fr-side": "all",
            "top-by": top_by,
            "lang": "en",
            "tags": "",
        }
        url = f"{BASE_URL}/api/whales/open-positions"
        resp = requests.get(url, headers=HEADERS, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") == 0:
            return data.get("data", [])
        return None
    except Exception as e:
        console.print(f"[red]获取持仓数据失败: {e}[/red]")
        return None


def fetch_liquidation(coin: str, interval: str = "1d") -> Optional[dict]:
    """获取清算数据"""
    try:
        url = f"{BASE_URL}/api/whales/coin-liquidation?coin={coin}&interval={interval}"
        resp = requests.get(url, headers=HEADERS, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") == 0:
            return data.get("data", {})
        return None
    except Exception as e:
        console.print(f"[red]获取清算数据失败: {e}[/red]")
        return None


# ───────────────────────────────────────────
# 数据格式化工具
# ───────────────────────────────────────────

def fmt_usd(value: Optional[float], decimals: int = 2) -> str:
    """格式化美元金额"""
    if value is None:
        return "N/A"
    if abs(value) >= 1_000_000:
        return f"${value / 1_000_000:.2f}M"
    if abs(value) >= 1_000:
        return f"${value / 1_000:.2f}K"
    return f"${value:.{decimals}f}"


def fmt_pnl(value: Optional[float]) -> Text:
    """格式化盈亏，带颜色"""
    if value is None:
        return Text("N/A", style="dim")
    text = fmt_usd(value)
    if value > 0:
        return Text(f"+{text}", style="bold green")
    elif value < 0:
        return Text(text, style="bold red")
    else:
        return Text(text, style="dim")


def fmt_price(value: Optional[float]) -> str:
    """格式化价格"""
    if value is None:
        return "N/A"
    if value >= 1000:
        return f"{value:,.2f}"
    elif value >= 1:
        return f"{value:.4f}"
    else:
        return f"{value:.6f}"


def fmt_time(ts_ms: Optional[int]) -> str:
    """格式化时间戳（毫秒）"""
    if ts_ms is None:
        return "N/A"
    try:
        dt = datetime.fromtimestamp(ts_ms / 1000)
        return dt.strftime("%m-%d %H:%M")
    except Exception:
        return "N/A"


def fmt_addr(addr: str) -> str:
    """缩短以太坊地址显示"""
    if not addr:
        return "N/A"
    return f"{addr[:6]}...{addr[-4:]}"


def pct_bar(long_count: int, short_count: int, width: int = 20) -> Text:
    """生成多空占比条形图"""
    total = long_count + short_count
    if total == 0:
        return Text("─" * width, style="dim")
    long_pct = long_count / total
    long_width = round(long_pct * width)
    short_width = width - long_width
    bar = Text()
    bar.append("▓" * long_width, style="bold green")
    bar.append("▓" * short_width, style="bold red")
    return bar


# ───────────────────────────────────────────
# 渲染 UI
# ───────────────────────────────────────────

def render_header(coin: str, refresh_interval: int, last_update: str) -> Panel:
    """渲染顶部标题栏"""
    title = Text()
    title.append("[HypeWatcher]  ", style="bold cyan")
    title.append(f"[ {coin} ]", style="bold yellow")
    title.append(f"  |  刷新: {refresh_interval}s", style="dim")
    title.append(f"  |  更新: {last_update}", style="dim")
    return Panel(Align.center(title), style="cyan", height=3)


def render_long_short_panel(coin: str, data: Optional[dict], liq_data: Optional[dict]) -> Panel:
    """渲染多空比例面板"""
    if not data:
        return Panel(
            Align.center(Text("暂无数据", style="dim")),
            title=f"[bold yellow][STATS] {coin} 多空比例[/bold yellow]",
            border_style="yellow",
        )

    long_count = data.get("longCount", 0)
    short_count = data.get("shortCount", 0)
    total = long_count + short_count
    long_pct = (long_count / total * 100) if total > 0 else 0
    short_pct = 100 - long_pct

    content = Table.grid(padding=(0, 2))
    content.add_column(justify="right", style="bold green", min_width=10)
    content.add_column(justify="center", min_width=24)
    content.add_column(justify="left", style="bold red", min_width=10)

    content.add_row(
        f"多头 {long_count}",
        pct_bar(long_count, short_count, 24),
        f"{short_count} 空头",
    )
    content.add_row(
        f"{long_pct:.1f}%",
        Text("─" * 24, style="dim"),
        f"{short_pct:.1f}%",
    )

    # 清算数据
    liq_text = Text()
    if liq_data:
        long_liq = liq_data.get("longUsd", 0)
        short_liq = liq_data.get("shortUsd", 0)
        liq_text.append(f"\n  多头清算: ", style="dim")
        liq_text.append(fmt_usd(long_liq), style="green")
        liq_text.append("  |  空头清算: ", style="dim")
        liq_text.append(fmt_usd(short_liq), style="red")

    return Panel(
        Align.center(
            Group(Text("\n"), content, liq_text)
        ),
        title=f"[bold yellow][STATS] {coin} 多空比例 & 清算 (24h)[/bold yellow]",
        border_style="yellow",
        height=8,
    )


def render_positions_table(positions: Optional[list], coin: str) -> Panel:
    """渲染鲸鱼持仓表格"""
    if positions is None:
        return Panel(
            Align.center(Text("加载数据中...", style="dim yellow")),
            title=f"[bold cyan][WHALES] {coin} 鲸鱼持仓列表[/bold cyan]",
            border_style="cyan",
        )

    if len(positions) == 0:
        return Panel(
            Align.center(Text("暂无持仓数据", style="dim")),
            title=f"[bold cyan][WHALES] {coin} 鲸鱼持仓列表[/bold cyan]",
            border_style="cyan",
        )

    table = Table(
        show_header=True,
        header_style="bold cyan",
        box=box.SIMPLE_HEAVY,
        border_style="bright_black",
        row_styles=["", "dim"],
        expand=True,
        show_edge=False,
    )

    table.add_column("#", style="dim", width=3, justify="right")
    table.add_column("地址", min_width=14)
    table.add_column("方向", width=4, justify="center")
    table.add_column("持仓价值", min_width=10, justify="right")
    table.add_column("未实现盈亏", min_width=12, justify="right")
    table.add_column("保证金", min_width=10, justify="right")
    table.add_column("开仓价", min_width=10, justify="right")
    table.add_column("清算价", min_width=10, justify="right")
    table.add_column("杠杆", width=5, justify="center")
    table.add_column("创建时间", min_width=12, justify="center")

    for idx, pos in enumerate(positions[:50], 1):
        # 判断方向
        pos_size = pos.get("positionSize", 0)
        if pos_size is None:
            direction_text = Text("─", style="dim", justify="center")
        elif pos_size > 0:
            direction_text = Text("多 ▲", style="bold green", justify="center")
        else:
            direction_text = Text("空 ▼", style="bold red", justify="center")

        pnl = pos.get("unrealizedPnL")
        pnl_text = fmt_pnl(pnl)

        liq_price = pos.get("liqPrice")
        entry_price = pos.get("entryPrice")

        # 清算价接近开仓价则标红警告
        liq_style = "white"
        if liq_price and entry_price:
            diff_pct = abs(liq_price - entry_price) / entry_price * 100
            if diff_pct < 10:
                liq_style = "bold red blink"
            elif diff_pct < 20:
                liq_style = "bold yellow"

        leverage = pos.get("leverage")
        leverage_text = f"{leverage}x" if leverage else "N/A"
        lev_style = "bold red" if leverage and leverage >= 20 else ("yellow" if leverage and leverage >= 10 else "white")

        table.add_row(
            str(idx),
            fmt_addr(pos.get("user", "")),
            direction_text,
            fmt_usd(pos.get("positionValueUsd")),
            pnl_text,
            fmt_usd(pos.get("marginBalance")),
            fmt_price(entry_price),
            Text(fmt_price(liq_price), style=liq_style),
            Text(leverage_text, style=lev_style),
            fmt_time(pos.get("createTime")),
        )

    total_long_value = sum(
        p.get("positionValueUsd", 0) or 0
        for p in positions
        if (p.get("positionSize") or 0) > 0
    )
    total_short_value = sum(
        p.get("positionValueUsd", 0) or 0
        for p in positions
        if (p.get("positionSize") or 0) < 0
    )

    subtitle = (
        f"[dim]共 {len(positions)} 条 · "
        f"多头总值: [green]{fmt_usd(total_long_value)}[/green] · "
        f"空头总值: [red]{fmt_usd(total_short_value)}[/red][/dim]"
    )

    return Panel(
        table,
        title=f"[bold cyan][WHALES] {coin} 鲸鱼持仓列表[/bold cyan]",
        subtitle=subtitle,
        border_style="cyan",
    )


def render_footer(coin: str, all_coins: list) -> Panel:
    """渲染底部操作提示"""
    hint = Text()
    hint.append("Ctrl+C 退出", style="bold yellow")
    hint.append("  |  ", style="dim")
    hint.append("切换币种: python watcher.py --coin ETH", style="dim cyan")
    hint.append("  |  当前: ", style="dim")
    hint.append(coin, style="bold green")
    return Panel(Align.center(hint), style="bright_black", height=3)


# ───────────────────────────────────────────
# 主监控逻辑
# ───────────────────────────────────────────

class WhaleMonitor:
    def __init__(self, coin: str = "BTC", refresh_interval: int = DEFAULT_REFRESH_INTERVAL):
        self.coin = coin.upper()
        self.refresh_interval = refresh_interval
        self.long_short_data = None
        self.positions_data = None
        self.liq_data = None
        self.last_update = "─"
        self.running = True
        self._lock = threading.Lock()

    def fetch_all(self):
        """拉取所有数据"""
        ls = fetch_long_short(self.coin)
        pos = fetch_open_positions(self.coin, take=50)
        liq = fetch_liquidation(self.coin)

        with self._lock:
            self.long_short_data = ls
            self.positions_data = pos
            self.liq_data = liq
            self.last_update = datetime.now().strftime("%H:%M:%S")

    def render(self) -> Layout:
        """渲染整个 UI 布局"""
        with self._lock:
            ls_data = self.long_short_data
            pos_data = self.positions_data
            liq_data = self.liq_data
            last_upd = self.last_update

        layout = Layout()
        layout.split_column(
            Layout(name="header", size=3),
            Layout(name="stats", size=8),
            Layout(name="positions"),
            Layout(name="footer", size=3),
        )

        layout["header"].update(render_header(self.coin, self.refresh_interval, last_upd))
        layout["stats"].update(render_long_short_panel(self.coin, ls_data, liq_data))
        layout["positions"].update(render_positions_table(pos_data, self.coin))
        layout["footer"].update(render_footer(self.coin, []))

        return layout

    def run(self):
        """启动监控主循环"""
        # 首次拉取
        console.print(Panel(
            Align.center(
                Text.assemble(
                    Text("[HypeWatcher] 启动中...\n", style="bold cyan"),
                    Text(f"监控币种: ", style="dim"),
                    Text(self.coin, style="bold yellow"),
                    Text(f"\n刷新间隔: {self.refresh_interval}s", style="dim"),
                )
            ),
            border_style="cyan",
        ))

        self.fetch_all()

        # 后台定时刷新线程
        def bg_refresh():
            while self.running:
                time.sleep(self.refresh_interval)
                if self.running:
                    self.fetch_all()

        thread = threading.Thread(target=bg_refresh, daemon=True)
        thread.start()

        # Rich Live 渲染
        try:
            with Live(
                self.render(),
                console=console,
                refresh_per_second=1,
                screen=True,
            ) as live:
                while self.running:
                    live.update(self.render())
                    time.sleep(0.5)
        except KeyboardInterrupt:
            self.running = False
            console.print("\n[bold yellow]监控已停止[/bold yellow]")


# ───────────────────────────────────────────
# 入口
# ───────────────────────────────────────────

def select_coin_interactive() -> str:
    """交互式选择币种"""
    console.print("\n[bold cyan]正在获取可用币种列表...[/bold cyan]")
    coins = fetch_coin_list()

    # 显示常用币种
    popular = ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "ADA", "AVAX", "ARB", "OP"]
    console.print("\n[bold yellow]常用币种:[/bold yellow]")
    cols = []
    for c in popular:
        cols.append(Text(c, style="bold green" if c in coins else "dim"))
    console.print(Columns(cols, padding=(0, 2)))

    console.print(f"\n[dim]支持 {len(coins)} 个币种, 输入币种名称 (默认 BTC):[/dim]")
    choice = Prompt.ask("[bold cyan]币种[/bold cyan]", default="BTC").strip().upper()

    if choice not in coins and choice not in popular:
        console.print(f"[yellow]警告: 未找到 {choice}，使用 BTC[/yellow]")
        choice = "BTC"
    return choice


def main():
    """主函数"""
    import argparse

    parser = argparse.ArgumentParser(
        description="HypeWatcher - Hyperliquid 鲸鱼持仓监控",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python watcher.py                    # 交互模式选择币种
  python watcher.py --coin BTC         # 监控 BTC
  python watcher.py --coin ETH -r 60   # 监控 ETH，每60秒刷新
  python watcher.py --list             # 列出所有可用币种
        """,
    )
    parser.add_argument("--coin", "-c", type=str, default=None, help="监控的币种 (如 BTC, ETH)")
    parser.add_argument("--refresh", "-r", type=int, default=DEFAULT_REFRESH_INTERVAL, help=f"刷新间隔秒数 (默认 {DEFAULT_REFRESH_INTERVAL})")
    parser.add_argument("--list", "-l", action="store_true", help="列出所有可用币种")

    args = parser.parse_args()

    console.print(Panel(
        Text.assemble(
            Text("[HypeWatcher]\n", style="bold cyan"),
            Text("Hyperliquid 鲸鱼持仓实时监控\n", style="dim"),
            Text("数据来源: hyperbot.network/whales", style="dim"),
        ),
        border_style="cyan",
        expand=False,
    ))

    if args.list:
        console.print("\n[bold cyan]正在获取可用币种列表...[/bold cyan]")
        coins = fetch_coin_list()
        console.print(f"\n[bold]共 {len(coins)} 个可用币种:[/bold]")
        cols = [Text(c, style="green") for c in coins]
        console.print(Columns(cols, padding=(0, 1)))
        return

    # 确定监控币种
    if args.coin:
        coin = args.coin.strip().upper()
    else:
        coin = select_coin_interactive()

    monitor = WhaleMonitor(coin=coin, refresh_interval=args.refresh)
    monitor.run()


if __name__ == "__main__":
    main()
