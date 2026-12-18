# PartnerBoost Amazon 数据爬虫工具

## 操作界面

运行下面的命令打开桌面操作界面。

```powershell
python partnerboost_gui.py
```

Windows 下也可以双击 `start_gui.bat` 启动。

界面可以填写抓取数量、每页数量、国家站点、PartnerBoost 分类 ID、关键词、品牌、价格和佣金门槛。留空“离线数据”时使用已登录的 Chrome 会话在线抓取，选择 JSONL 文件时可以离线重新筛选。结果分类支持品牌、PartnerBoost 分类字段和销量区间。

这个工具复用已登录的 Chrome 会话，抓取 PartnerBoost Amazon Offers & Links 接口，并按销量、佣金、价格、品牌和关键词筛选商品。结果会导出为 Excel 和 JSONL。商品分类可以使用品牌、接口分类字段或销量区间。

## 安装

```powershell
python -m pip install -r requirements.txt
```

在已登录 PartnerBoost 的 Chrome 中打开 `chrome://inspect/#remote-debugging` 并启用远程调试。工具会自动打开 Offers & Links 标签页。需要时可使用 `--debug-port 9222` 连接手动启动的 Chrome 调试端口。

## 常用命令

```powershell
# 抓取 2,000 条，筛选月购买量 20,000+ 且单笔佣金 $4+，按品牌生成分类工作表
python partnerboost_crawler.py --limit 2000 --min-sales 20000 --min-payout 4 --classify-by brand

# 自定义数量、品类、价格和关键词
python partnerboost_crawler.py --limit 5000 --category-id 123 --min-price 20 --max-price 150 --keyword vacuum

# 查看当前美国站可用分类及分类 ID
python partnerboost_crawler.py --list-categories

# 按销量区间分类，并把佣金门槛提高到 $8
python partnerboost_crawler.py --limit 1000 --min-payout 8 --classify-by sales-band --output us-report.xlsx

# 使用以前保存的 JSONL 离线重新筛选，不访问网站
python partnerboost_crawler.py --input-jsonl old-capture.jsonl --min-sales 10000 --min-payout 8 --output rerun.xlsx
```

## 参数

`--limit` 控制最多抓取的商品数。`--page-size` 控制每页数量。`--category-id` 传入 PartnerBoost 分类 ID，`--list-categories` 可以先查看可用分类。`--keyword` 按商品名称筛选，`--brand` 按品牌或商家筛选。`--min-sales`、`--min-payout`、`--min-price` 和 `--max-price` 控制入选门槛。`--classify-by` 可选 `none`、`brand`、`category` 和 `sales-band`。

程序会保留接口原始顺序，按 Offer ID 去重。缺少 Offer ID 时使用 SKU、ASIN、商品链接或商品名称作为去重键。购买量使用页面显示的下限，例如 `50K+ bought in past month` 按 50,000 计算。佣金优先使用接口的 `commission_value`，缺少时按售价乘 ATT 佣金率估算。
