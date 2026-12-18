"""PartnerBoost Amazon crawler desktop interface.

Run this file with ``python partnerboost_gui.py``.  It launches the existing
partnerboost_crawler.py process in a worker thread so the window stays usable.
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk


ROOT = Path(__file__).resolve().parent
CRAWLER = ROOT / "partnerboost_crawler.py"


class PartnerBoostApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("PartnerBoost Amazon 数据工具")
        self.geometry("980x760")
        self.minsize(860, 650)
        self.configure(bg="#F4F7FB")
        self.process: subprocess.Popen[str] | None = None
        self.output_queue: queue.Queue[str] = queue.Queue()
        self.worker: threading.Thread | None = None

        self.vars = {
            "country": tk.StringVar(value="US"),
            "limit": tk.StringVar(value="2000"),
            "page_size": tk.StringVar(value="50"),
            "category_id": tk.StringVar(),
            "keyword": tk.StringVar(),
            "brand": tk.StringVar(),
            "min_sales": tk.StringVar(value="20000"),
            "min_payout": tk.StringVar(value="4"),
            "min_price": tk.StringVar(),
            "max_price": tk.StringVar(),
            "classify_by": tk.StringVar(value="不分类"),
            "input_jsonl": tk.StringVar(),
            "output": tk.StringVar(value=str(ROOT / "partnerboost-report.xlsx")),
        }
        self._configure_style()
        self._build_ui()
        self.after(100, self._drain_output)
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _configure_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("vista")
        except tk.TclError:
            style.theme_use("clam")
        style.configure("TFrame", background="#F4F7FB")
        style.configure("Card.TFrame", background="#FFFFFF")
        style.configure("Title.TLabel", background="#F4F7FB", foreground="#15304E", font=("Segoe UI", 20, "bold"))
        style.configure("Subtitle.TLabel", background="#F4F7FB", foreground="#637083", font=("Segoe UI", 10))
        style.configure("CardTitle.TLabel", background="#FFFFFF", foreground="#15304E", font=("Segoe UI", 11, "bold"))
        style.configure("Field.TLabel", background="#FFFFFF", foreground="#405166", font=("Segoe UI", 9))
        style.configure("Primary.TButton", font=("Segoe UI", 10, "bold"), padding=(18, 8))
        style.configure("Secondary.TButton", padding=(12, 6))

    def _build_ui(self) -> None:
        outer = ttk.Frame(self, padding=(24, 20, 24, 18))
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="PartnerBoost Amazon 数据工具", style="Title.TLabel").pack(anchor="w")
        ttk.Label(outer, text="设置抓取数量、分类和筛选条件，然后启动任务。", style="Subtitle.TLabel").pack(anchor="w", pady=(4, 16))

        content = ttk.Frame(outer)
        content.pack(fill="both", expand=True)
        content.columnconfigure(0, weight=1)
        content.columnconfigure(1, weight=1)
        content.rowconfigure(2, weight=1)

        self._build_card(content, 0, 0, "抓取设置", [
            ("国家站点", "country", "entry"),
            ("抓取数量", "limit", "entry"),
            ("每页数量", "page_size", "entry"),
            ("分类 ID", "category_id", "entry"),
            ("关键词", "keyword", "entry"),
            ("品牌", "brand", "entry"),
        ])
        self._build_card(content, 0, 1, "筛选与分类", [
            ("最低月购买量", "min_sales", "entry"),
            ("最低单笔佣金", "min_payout", "entry"),
            ("最低价格", "min_price", "entry"),
            ("最高价格", "max_price", "entry"),
            ("结果分类", "classify_by", "combo"),
        ])

        source = ttk.Frame(content, style="Card.TFrame", padding=16)
        source.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        source.columnconfigure(1, weight=1)
        ttk.Label(source, text="离线数据", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 12))
        ttk.Entry(source, textvariable=self.vars["input_jsonl"]).grid(row=0, column=1, sticky="ew")
        self.offline_browse_button = ttk.Button(source, text="选择 JSONL", style="Secondary.TButton", command=self._choose_input)
        self.offline_browse_button.grid(row=0, column=2, padx=(8, 0))
        ttk.Label(source, text="留空时使用当前 Chrome 登录会话在线抓取", style="Field.TLabel").grid(row=1, column=1, sticky="w", pady=(7, 0))

        log_card = ttk.Frame(content, style="Card.TFrame", padding=16)
        log_card.grid(row=2, column=0, columnspan=2, sticky="nsew", pady=(14, 0))
        log_card.columnconfigure(0, weight=1)
        log_card.rowconfigure(1, weight=1)
        ttk.Label(log_card, text="运行日志", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
        self.log = tk.Text(log_card, height=12, wrap="word", bg="#101A29", fg="#DCE8F5", insertbackground="#FFFFFF",
                           relief="flat", padx=12, pady=10, font=("Consolas", 9))
        self.log.grid(row=1, column=0, sticky="nsew", pady=(9, 0))
        scrollbar = ttk.Scrollbar(log_card, orient="vertical", command=self.log.yview)
        scrollbar.grid(row=1, column=1, sticky="ns", pady=(9, 0))
        self.log.configure(yscrollcommand=scrollbar.set)

        footer = ttk.Frame(outer)
        footer.pack(fill="x", pady=(14, 0))
        footer.columnconfigure(0, weight=1)
        ttk.Label(footer, textvariable=self.vars["output"], foreground="#637083").grid(row=0, column=0, sticky="w")
        ttk.Button(footer, text="输出文件", style="Secondary.TButton", command=self._choose_output).grid(row=0, column=1, padx=(8, 0))
        self.categories_button = ttk.Button(footer, text="查看分类", style="Secondary.TButton", command=self._list_categories)
        self.categories_button.grid(row=0, column=2, padx=(8, 0))
        self.open_button = ttk.Button(footer, text="打开结果目录", style="Secondary.TButton", command=self._open_output_folder)
        self.open_button.grid(row=0, column=3, padx=(8, 0))
        self.start_button = ttk.Button(footer, text="开始抓取", style="Primary.TButton", command=self._start)
        self.start_button.grid(row=0, column=4, padx=(12, 0))
        self.stop_button = ttk.Button(footer, text="停止", style="Secondary.TButton", command=self._stop, state="disabled")
        self.stop_button.grid(row=0, column=5, padx=(8, 0))

    def _build_card(self, parent: ttk.Frame, row: int, column: int, title: str, fields: list[tuple[str, str, str]]) -> None:
        card = ttk.Frame(parent, style="Card.TFrame", padding=16)
        card.grid(row=row, column=column, sticky="nsew", padx=(0, 7) if column == 0 else (7, 0))
        card.columnconfigure(1, weight=1)
        ttk.Label(card, text=title, style="CardTitle.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        for index, (label, key, kind) in enumerate(fields, 1):
            ttk.Label(card, text=label, style="Field.TLabel").grid(row=index, column=0, sticky="w", pady=4, padx=(0, 10))
            if kind == "combo":
                widget = ttk.Combobox(card, textvariable=self.vars[key], values=("不分类", "按品牌", "按分类", "按销量区间"), state="readonly")
            else:
                widget = ttk.Entry(card, textvariable=self.vars[key])
            widget.grid(row=index, column=1, sticky="ew", pady=4)

    def _choose_input(self) -> None:
        path = filedialog.askopenfilename(title="选择 JSONL 文件", filetypes=(("JSONL 文件", "*.jsonl"), ("所有文件", "*.*")))
        if path:
            self.vars["input_jsonl"].set(path)

    def _choose_output(self) -> None:
        path = filedialog.asksaveasfilename(title="选择结果文件", defaultextension=".xlsx", filetypes=(("Excel 文件", "*.xlsx"), ("所有文件", "*.*")))
        if path:
            self.vars["output"].set(path)

    def _open_output_folder(self) -> None:
        path = Path(self.vars["output"].get()).expanduser()
        folder = path.parent if path.parent.exists() else ROOT
        os.startfile(str(folder))

    def _list_categories(self) -> None:
        self._run(["--country", self.vars["country"].get().strip() or "US", "--list-categories"], "正在读取商品分类...")

    def _start(self) -> None:
        try:
            limit = int(self.vars["limit"].get())
            page_size = int(self.vars["page_size"].get())
            min_sales = int(self.vars["min_sales"].get())
            float(self.vars["min_payout"].get())
            for key in ("min_price", "max_price"):
                if self.vars[key].get().strip():
                    float(self.vars[key].get())
            if limit <= 0 or page_size <= 0 or min_sales < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("参数错误", "抓取数量、每页数量和最低月购买量必须是有效数字，价格和佣金也必须是数字。")
            return
        args = ["--limit", str(limit), "--page-size", str(page_size), "--country", self.vars["country"].get().strip() or "US",
                "--min-sales", str(min_sales), "--min-payout", self.vars["min_payout"].get().strip(), "--output", self.vars["output"].get().strip()]
        mapping = (("category_id", "--category-id"), ("keyword", "--keyword"), ("brand", "--brand"),
                   ("min_price", "--min-price"), ("max_price", "--max-price"))
        for key, option in mapping:
            value = self.vars[key].get().strip()
            if value:
                args.extend((option, value))
        classify = {"不分类": "none", "按品牌": "brand", "按分类": "category", "按销量区间": "sales-band"}[self.vars["classify_by"].get()]
        args.extend(("--classify-by", classify))
        input_jsonl = self.vars["input_jsonl"].get().strip()
        if input_jsonl:
            args.extend(("--input-jsonl", input_jsonl))
        self._run(args, "准备启动任务...")

    def _run(self, args: list[str], initial_message: str) -> None:
        if self.process and self.process.poll() is None:
            messagebox.showinfo("任务进行中", "当前已有一个任务正在运行。")
            return
        if not CRAWLER.exists():
            messagebox.showerror("文件缺失", f"找不到爬虫文件\n{CRAWLER}")
            return
        self.log.delete("1.0", "end")
        self._write_log(initial_message)
        command = [sys.executable, str(CRAWLER), *args]
        self.process = subprocess.Popen(command, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        text=True, encoding="utf-8", errors="replace", bufsize=1)
        self.start_button.configure(state="disabled")
        self.categories_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.worker = threading.Thread(target=self._read_process, daemon=True)
        self.worker.start()

    def _read_process(self) -> None:
        assert self.process is not None
        if self.process.stdout:
            for line in self.process.stdout:
                self.output_queue.put(line.rstrip())
        code = self.process.wait()
        self.output_queue.put(f"__PROCESS_DONE__:{code}")

    def _drain_output(self) -> None:
        try:
            while True:
                line = self.output_queue.get_nowait()
                if line.startswith("__PROCESS_DONE__:"):
                    code = int(line.split(":", 1)[1])
                    self.start_button.configure(state="normal")
                    self.categories_button.configure(state="normal")
                    self.stop_button.configure(state="disabled")
                    self._write_log("任务完成。" if code == 0 else f"任务失败，退出码 {code}。")
                    if code == 0 and self.vars["input_jsonl"].get().strip() == "":
                        messagebox.showinfo("任务完成", "抓取和分析已完成，可以打开结果目录查看 Excel 文件。")
                else:
                    self._write_log(line)
        except queue.Empty:
            pass
        self.after(100, self._drain_output)

    def _write_log(self, message: str) -> None:
        self.log.insert("end", message + "\n")
        self.log.see("end")

    def _stop(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            self._write_log("已请求停止任务。")

    def _close(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
        self.destroy()


if __name__ == "__main__":
    PartnerBoostApp().mainloop()
