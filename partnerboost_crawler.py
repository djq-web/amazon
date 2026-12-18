"""PartnerBoost Amazon data crawler and analyzer.

The live mode reuses a logged-in Chrome session through Chrome DevTools Protocol.
The offline mode accepts a JSONL capture produced by this tool and regenerates
the filtered reports without contacting PartnerBoost.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit


PAGE_ENDPOINT = "/a/amazon_datafeed/search_all"
CATEGORY_ENDPOINT = "/a/amazon_datafeed/product_category"
OFFERS_URL = "https://app.partnerboost.com/partner/amazon-offers"


def decimal_value(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value).strip().replace(",", "").replace("$", "").replace("%", ""))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def sales_lower_bound(value: Any) -> int | None:
    if value is None:
        return None
    text = str(value).strip().strip('"').replace("\\u201c", '"').replace("\\u201d", '"')
    match = re.fullmatch(
        r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*([KM]?)\s*(?:\+|以上)?"
        r"(?:\s*(?:bought|purchased)\s+in\s+(?:the\s+)?past\s+month)?",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    number = decimal_value(match.group(1))
    if number is None:
        return None
    multiplier = {"": 1, "K": 1_000, "M": 1_000_000}[match.group(2).upper()]
    return int(number * multiplier)


def product_id(row: dict[str, Any]) -> str:
    return str(row.get("id") or row.get("sku") or row.get("asin") or row.get("url") or row.get("name") or "")


def payout(row: dict[str, Any]) -> Decimal | None:
    value = decimal_value(row.get("commission_value"))
    if value is not None:
        return value
    price = decimal_value(row.get("ori_price"))
    rate = decimal_value(row.get("commission_rate"))
    if price is not None and rate is not None and str(row.get("commission_type")) == "1":
        return (price * rate / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return None


def as_number(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def category_label(row: dict[str, Any]) -> str:
    for key in ("category_name", "product_category_name", "category"):
        value = row.get(key)
        if value:
            return str(value)
    category_id = row.get("product_category_id") or row.get("category_id")
    if category_id:
        return f"分类 {category_id}"
    return "未分类"


def classify(row: dict[str, Any], mode: str) -> str:
    if mode == "brand":
        return str(row.get("brand_name") or row.get("sitename") or "未分类")
    if mode == "category":
        return category_label(row)
    if mode == "sales-band":
        sales = sales_lower_bound(row.get("recent_sales"))
        if sales is None:
            return "未知销量"
        if sales >= 50_000:
            return "50K+"
        if sales >= 20_000:
            return "20K-49K"
        if sales >= 10_000:
            return "10K-19K"
        if sales >= 5_000:
            return "5K-9K"
        return "低于 5K"
    return "全部"


@dataclass
class Settings:
    country: str = "US"
    limit: int = 2_000
    page_size: int = 50
    category_id: int | None = None
    keyword: str | None = None
    brand: str | None = None
    min_sales: int = 20_000
    min_payout: Decimal = Decimal("4")
    min_price: Decimal | None = None
    max_price: Decimal | None = None
    classify_by: str = "none"


class ChromeConnection:
    def __init__(self, port: int, browser_path: str, websocket_module: Any):
        self._socket = websocket_module.create_connection(
            f"ws://127.0.0.1:{port}{browser_path}", timeout=120, suppress_origin=True
        )
        self._next_id = 0

    def call(self, method: str, params: dict[str, Any] | None = None, session: str | None = None) -> dict[str, Any]:
        self._next_id += 1
        request: dict[str, Any] = {"id": self._next_id, "method": method, "params": params or {}}
        if session:
            request["sessionId"] = session
        self._socket.send(json.dumps(request))
        while True:
            response = json.loads(self._socket.recv())
            if response.get("id") != self._next_id:
                continue
            if "error" in response:
                raise RuntimeError(response["error"].get("message", "Chrome request failed"))
            return response.get("result", {})

    def close(self) -> None:
        self._socket.close()

    def evaluate(self, expression: str, session: str) -> Any:
        result = self.call(
            "Runtime.evaluate",
            {"expression": expression, "awaitPromise": True, "returnByValue": True},
            session,
        )
        if "exceptionDetails" in result:
            raise RuntimeError("Chrome 页面执行请求失败")
        return result.get("result", {}).get("value")


def connect_to_chrome(debug_port: int | None = None) -> tuple[ChromeConnection, str]:
    try:
        import websocket
    except ImportError as error:
        raise RuntimeError("缺少 websocket-client，请先运行 python -m pip install -r requirements.txt") from error

    active_port = Path.home() / "AppData/Local/Google/Chrome/User Data/DevToolsActivePort"
    if debug_port is None:
        if not active_port.exists():
            raise RuntimeError(
                "找不到 Chrome 调试端口。请在 Chrome 打开 chrome://inspect/#remote-debugging 并开启远程调试，"
                "或者使用 --debug-port 指定端口。"
            )
        lines = active_port.read_text(encoding="ascii").splitlines()
        debug_port, browser_path = int(lines[0]), lines[1]
    else:
        import urllib.request

        with urllib.request.urlopen(f"http://127.0.0.1:{debug_port}/json/version", timeout=5) as response:
            browser_path = json.load(response)["webSocketDebuggerUrl"].split(f"127.0.0.1:{debug_port}", 1)[1]
    connection = ChromeConnection(debug_port, browser_path, websocket)
    targets = connection.call("Target.getTargets").get("targetInfos", [])
    offer_tabs = [
        tab for tab in targets
        if tab.get("type") == "page" and urlsplit(tab.get("url", "")).hostname == "app.partnerboost.com"
        and urlsplit(tab.get("url", "")).path.rstrip("/") == "/partner/amazon-offers"
    ]
    if offer_tabs:
        target_id = offer_tabs[0]["targetId"]
    else:
        partner_tabs = [
            tab for tab in targets
            if tab.get("type") == "page" and urlsplit(tab.get("url", "")).hostname == "app.partnerboost.com"
        ]
        options: dict[str, Any] = {"url": OFFERS_URL, "background": True}
        if partner_tabs and partner_tabs[0].get("browserContextId"):
            options["browserContextId"] = partner_tabs[0]["browserContextId"]
        target_id = connection.call("Target.createTarget", options)["targetId"]
        print("已在当前 Chrome 会话打开 Offers & Links。", flush=True)
    session = connection.call("Target.attachToTarget", {"targetId": target_id, "flatten": True})["sessionId"]
    for _ in range(30):
        state = connection.evaluate(
            """({path: location.pathname, ready: Boolean(document.querySelector('.amazon-offers-page')?.__vue__?.axios ??
            document.querySelector('#app')?.__vue__?.axios)})""",
            session,
        )
        if state and state.get("ready"):
            return connection, session
        time.sleep(0.7)
    connection.close()
    raise RuntimeError("Offers & Links 页面未完成加载")


def fetch_live(settings: Settings, debug_port: int | None, output_jsonl: Path) -> list[dict[str, Any]]:
    connection, session = connect_to_chrome(debug_port)
    query = """
    (async () => {
      const app = document.querySelector('.amazon-offers-page')?.__vue__ ?? document.querySelector('#app')?.__vue__;
      if (!app?.axios) return {error: 'PartnerBoost 页面尚未准备好'};
      try {
        const answer = await app.axios.get('/a/amazon_datafeed/search_all', {
          params: {country_code: [__COUNTRY__], page_size: __SIZE__, page_num: __PAGE__,
                   product_category_id: __CATEGORY__, keywords: __KEYWORD__},
          skipPending: true, silentDiscoveryAccess: true, timeout: 20000
        });
        return Number(answer.code) === 0 ? {rows: answer.data?.data || [], noMore: answer.data?.noMore || false} :
          {error: String(answer.message || '接口请求失败'), code: answer.code};
      } catch (error) { return {error: String(error.message || error)}; }
    })()
    """
    records: list[dict[str, Any]] = []
    try:
        pages = (settings.limit + settings.page_size - 1) // settings.page_size
        for page in range(1, pages + 1):
            expression = (query.replace("__COUNTRY__", json.dumps(settings.country))
                          .replace("__SIZE__", str(settings.page_size)).replace("__PAGE__", str(page))
                          .replace("__CATEGORY__", json.dumps(settings.category_id))
                          .replace("__KEYWORD__", json.dumps(settings.keyword)))
            result = connection.evaluate(expression, session)
            if not result or result.get("error"):
                raise RuntimeError(f"第 {page} 页请求失败：{(result or {}).get('error', '未知错误')}")
            rows = result.get("rows")
            if not isinstance(rows, list):
                raise RuntimeError(f"第 {page} 页返回格式异常")
            rows = rows[: max(0, settings.limit - len(records))]
            page_record = {"page": page, "noMore": bool(result.get("noMore")),
                           "collectedAt": datetime.now(timezone.utc).isoformat(), "rows": rows}
            mode = "w" if page == 1 else "a"
            with output_jsonl.open(mode, encoding="utf-8") as destination:
                destination.write(json.dumps(page_record, ensure_ascii=False, separators=(",", ":")) + "\n")
            records.extend(rows)
            print(f"已抓取第 {page} 页，累计 {len(records)} 条。", flush=True)
            if result.get("noMore") or len(records) >= settings.limit:
                break
            time.sleep(0.5)
    finally:
        connection.close()
    return records


def list_categories(country: str, debug_port: int | None) -> None:
    connection, session = connect_to_chrome(debug_port)
    expression = f"""
    (async () => {{
      const app = document.querySelector('.amazon-offers-page')?.__vue__ ?? document.querySelector('#app')?.__vue__;
      if (!app?.axios) return {{error: 'PartnerBoost 页面尚未准备好'}};
      const answer = await app.axios.get('{CATEGORY_ENDPOINT}', {{params: {{country_code: {json.dumps(country)}}}}});
      return answer.code === 0 ? answer.data : {{error: answer.message, code: answer.code}};
    }})()
    """
    try:
        result = connection.evaluate(expression, session)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        connection.close()


def deduplicate(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        key = product_id(row)
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        result.append(row)
    return result


def filtered_rows(rows: Iterable[dict[str, Any]], settings: Settings) -> list[dict[str, Any]]:
    result = []
    for row in rows:
        sales = sales_lower_bound(row.get("recent_sales"))
        current_payout = payout(row)
        price = decimal_value(row.get("ori_price"))
        if sales is None or sales < settings.min_sales or current_payout is None or current_payout < settings.min_payout:
            continue
        if settings.min_price is not None and (price is None or price < settings.min_price):
            continue
        if settings.max_price is not None and (price is None or price > settings.max_price):
            continue
        if settings.brand and settings.brand.lower() not in str(row.get("brand_name") or row.get("sitename") or "").lower():
            continue
        if settings.keyword and settings.keyword.lower() not in str(row.get("name") or "").lower():
            continue
        result.append(row)
    return sorted(
        result,
        key=lambda row: (
            -(sales_lower_bound(row.get("recent_sales")) or 0),
            -(payout(row) or Decimal("0")),
        ),
    )


def display_rows(rows: Iterable[dict[str, Any]], settings: Settings, selected: bool = True) -> list[list[Any]]:
    headers = ["初筛结果", "分类", "Offer ID", "ASIN/SKU", "品牌或商家", "商品", "月购买量下限",
               "月购买量原文", "售价（USD）", "ATT 佣金率", "ATT 预估单笔佣金（USD）", "评分", "评论数", "商品链接"]
    result = [headers]
    for row in rows:
        sales = sales_lower_bound(row.get("recent_sales"))
        current_payout = payout(row)
        result.append(["入选" if selected else "接口记录", classify(row, settings.classify_by), row.get("id"), row.get("asin") or row.get("sku"),
                       row.get("brand_name") or row.get("sitename"), row.get("name"), sales, row.get("recent_sales"),
                       as_number(decimal_value(row.get("ori_price"))), as_number(decimal_value(row.get("commission_rate"))) / 100
                       if decimal_value(row.get("commission_rate")) is not None else None, as_number(current_payout),
                       as_number(decimal_value(row.get("amazon_rating"))), as_number(decimal_value(row.get("amazon_reviews"))), row.get("url")])
    return result


def write_reports(rows: list[dict[str, Any]], settings: Settings, output: Path, raw_jsonl: Path) -> None:
    unique = deduplicate(rows)
    selected = filtered_rows(unique, settings)
    selected_table = display_rows(selected, settings)
    all_table = display_rows(unique, settings, selected=False)
    summary = [
        ["PartnerBoost Amazon 数据筛选", None], ["国家站点", settings.country], ["原始条数", len(rows)],
        ["去重后条数", len(unique)], ["入选条数", len(selected)], ["抓取数量上限", settings.limit],
        ["分类方式", settings.classify_by], ["筛选门槛", f"购买量 >= {settings.min_sales}, 单笔佣金 >= ${settings.min_payout}"],
    ]
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
    except ImportError:
        selected_path = output.with_suffix(".csv")
        all_path = output.with_name(output.stem + "-all.csv")
        write_csv(selected_path, selected_table)
        write_csv(all_path, all_table)
        print("未安装 openpyxl，已导出 CSV 文件。", file=sys.stderr)
    else:
        book = Workbook()
        summary_sheet = book.active
        summary_sheet.title = "筛选分析"
        for row in summary:
            summary_sheet.append(row)
        sheets: dict[str, list[list[Any]]] = {"入选商品": selected_table, "接口商品明细": all_table}
        if settings.classify_by != "none":
            grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for row in selected:
                grouped[classify(row, settings.classify_by)].append(row)
            for label, group in sorted(grouped.items()):
                sheet_name = re.sub(r"[\\/*?:\[\]]", "_", label)[:31] or "未分类"
                sheets[f"分类-{sheet_name}"] = display_rows(group, settings)
        for name, table in sheets.items():
            sheet = book.create_sheet(name[:31])
            for row in table:
                sheet.append(row)
            for cell in sheet[1]:
                cell.fill = PatternFill("solid", fgColor="15304E")
                cell.font = Font(color="FFFFFF", bold=True)
                cell.alignment = Alignment(wrap_text=True)
            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = sheet.dimensions
            for column in sheet.columns:
                sheet.column_dimensions[column[0].column_letter].width = min(max(max(len(str(cell.value or "")) for cell in column) + 2, 12), 55)
        book.save(output)
    with raw_jsonl.open("w", encoding="utf-8") as destination:
        for row in rows:
            destination.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(f"原始数据 {len(rows)} 条，去重后 {len(unique)} 条，筛选入选 {len(selected)} 条。")
    print(f"报告文件：{output if output.exists() else output.with_suffix('.csv')}")
    print(f"原始数据：{raw_jsonl}")


def write_csv(path: Path, table: list[list[Any]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as destination:
        csv.writer(destination).writerows(table)


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        if "rows" in item:
            rows.extend(item["rows"])
        else:
            rows.append(item)
    return rows


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="PartnerBoost Amazon 商品抓取、筛选和分类工具")
    parser.add_argument("--limit", type=int, default=2_000, help="最多抓取多少条，默认 2000")
    parser.add_argument("--page-size", type=int, default=50, help="接口每页条数，默认 50")
    parser.add_argument("--country", default="US", help="国家站点代码，默认 US")
    parser.add_argument("--category-id", type=int, help="PartnerBoost 商品分类 ID")
    parser.add_argument("--list-categories", action="store_true", help="列出当前国家站点的商品分类并退出")
    parser.add_argument("--keyword", help="商品名称关键词")
    parser.add_argument("--brand", help="品牌名称关键词")
    parser.add_argument("--min-sales", type=int, default=20_000, help="最低月购买量，默认 20000")
    parser.add_argument("--min-payout", type=Decimal, default=Decimal("4"), help="最低预估单笔佣金，默认 4")
    parser.add_argument("--min-price", type=Decimal)
    parser.add_argument("--max-price", type=Decimal)
    parser.add_argument("--classify-by", choices=("none", "brand", "category", "sales-band"), default="none")
    parser.add_argument("--input-jsonl", type=Path, help="使用已有 JSONL 离线生成报告")
    parser.add_argument("--output", type=Path, default=Path("partnerboost-report.xlsx"))
    parser.add_argument("--raw-output", type=Path, help="原始数据 JSONL 输出路径")
    parser.add_argument("--debug-port", type=int, help="Chrome DevTools 端口，例如 9222")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.limit <= 0 or args.page_size <= 0:
        print("--limit 和 --page-size 必须大于 0", file=sys.stderr)
        return 2
    settings = Settings(args.country.upper(), args.limit, args.page_size, args.category_id, args.keyword, args.brand,
                        args.min_sales, args.min_payout, args.min_price, args.max_price, args.classify_by)
    raw_jsonl = args.raw_output or args.output.with_suffix(".jsonl")
    try:
        if args.list_categories:
            list_categories(settings.country, args.debug_port)
            return 0
        if args.input_jsonl:
            rows = load_jsonl(args.input_jsonl)
            if len(rows) > settings.limit:
                rows = rows[:settings.limit]
        else:
            rows = fetch_live(settings, args.debug_port, raw_jsonl)
        write_reports(rows, settings, args.output, raw_jsonl)
    except Exception as error:
        print(f"执行失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
