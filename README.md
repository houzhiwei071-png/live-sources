# 各国直播源自动爬虫

## 订阅链接（永久地址，每天凌晨自动更新）

在 Rove / TVBox 里添加直播源时填下面任意一个地址，加一次就行，源会自动换新：

- 国内台（央视/卫视/地方/港澳台）：
  - `https://gh-proxy.com/https://raw.githubusercontent.com/houzhiwei071-png/live-sources/main/output/cn.m3u`（更新最快）
  - `https://cdn.jsdelivr.net/gh/houzhiwei071-png/live-sources@main/output/cn.m3u`（缓存最长约 12 小时）
  - `https://raw.githubusercontent.com/houzhiwei071-png/live-sources/main/output/cn.m3u`
- 全球各国总表（按国家分组）：
  - `https://gh-proxy.com/https://raw.githubusercontent.com/houzhiwei071-png/live-sources/main/output/index.country.m3u`
  - `https://cdn.jsdelivr.net/gh/houzhiwei071-png/live-sources@main/output/index.country.m3u`
  - `https://raw.githubusercontent.com/houzhiwei071-png/live-sources/main/output/index.country.m3u`
- 单个国家：把 `cn.m3u` 换成国家代码，如美国 `us.m3u`、日本 `jp.m3u`、英国 `uk.m3u`

国内网络优先用 jsDelivr 那个（raw.githubusercontent 在国内常被墙）。
每天北京时间凌晨约 4 点由 GitHub Actions 自动抓取合并更新本仓库（.github/workflows/update.yml，不依赖任何个人设备）（同台多条线路同名，一条播不了换下一条）。

独立脚本，零依赖（只用 Python 3.8+ 标准库），不用装任何包。

## 它干什么

1. 从公开种子源抓直播频道清单，默认是 iptv-org 的全球公开源（按国家分组，
   一万三千多条、190 个国家/地区），再自动补国内直播种子源（见下）。
2. 解析台名、国家、分类、台标、Referer、User-Agent，按地址去重。
3. 并发验活：请求 m3u8 清单并拉第一个分片，能拉到才算通。
   - 通 → 按延迟从低到高排前面
   - 401/403/451 → 标「[可能地域锁]」排后面，不删（换个网络可能就通）
   - 死链 → 不进正式清单，单独放 `dead.m3u`
4. 按国家输出文件。

只抓公开可访问的直播流，不破解付费/DRM 频道。

## 国内直播种子源（默认开启）

iptv-org 的中国台只有 164 条、偏地方台，所以脚本内置了 5 个国内社区源补齐
央视/卫视/地方/港澳台（2026-12-14 实测条数与更新时间）：

| 种子 | 条数 | 最近更新 | 备注 |
|---|---|---|---|
| suxuang/myIPTV (ipv4) | 1226 | 2026-12-10 | 央视/卫视/地方/港澳台/咪咕最全 |
| Guovin/iptv-api (ipv4) | 431 | 2026-08-27 | 自动测速生成，文件旧但抽样通率最高 |
| hujingguang/ChinaIPTV | 73 | 2026-12-13 | 更新最勤 |
| Kimentanm/aptv | 120 | 2026-11-07 | 央视/卫视/4K |
| YueChan/Live | 96 | 2026-12-09 | 国内 IP 源，境外验活全超时，家里测才准 |

合并去重后中国台从 164 条涨到约 1988 条（1265 个不同台名，同台多条备用线路）。
分组名已归一化（📡卫视频道/卫视台 → 卫视），单国文件按央视/卫视/港澳台/地方…
分组；分组名带「付费」的默认剔除（`--keep-paid` 保留）。

- 不想要国内种子：`--no-cn-seeds`
- 家里有 IPv6 想加 IPv6 源：`--cn-ipv6`（文件停在 2025 年且多锁本省，默认不开）
- 同台线路太多想瘦身：`--max-lines 3`（每台最多留 3 条）

## 用法

```bash
# 全部国家 + 验活（频道多，跑得久，建议挂后台/定时任务）
python3 live_crawler.py

# 全部国家，不验活，几秒出清单
python3 live_crawler.py --no-check

# 只抓几个国家（英国代码是 uk 不是 gb，写 gb 会自动纠正）
python3 live_crawler.py --countries cn,hk,tw,us,uk,jp,kr

# 只抓国内台并验活（在家里网络跑结果才准；同台最多 3 条线路）
python3 live_crawler.py --countries cn --max-lines 3

# 试跑：每国最多 50 条
python3 live_crawler.py --countries cn,us --limit 50

# 加自己的种子源（可以是网址，也可以是本地 m3u 文件，可重复加）
python3 live_crawler.py --seed https://example.com/list.m3u --seed ./my.m3u

# 种子写在文件里，一行一个
python3 live_crawler.py --seeds-file seeds.txt

# 调并发和超时
python3 live_crawler.py --workers 24 --timeout 10 --out output
```

## 输出（默认在 output/ 目录）

| 文件 | 说明 |
|---|---|
| `cn.m3u` / `us.m3u` / … | 每个国家一份，按分类分组（央视/卫视…） |
| `cn.txt` / `us.txt` / … | 单国 TVBox txt，按分类分 genre |
| `index.country.m3u` | 全球总表，按国家分组，Rove 里加这一个就够 |
| `index.txt` | TVBox txt 格式总表（txt 带不了 Referer/UA，个别台会播不了） |
| `dead.m3u` | 验活判死的，留着排查用 |
| `report.json` | 每国总数/通/地域锁/死链统计 |

m3u 里保留了台标和 Referer/User-Agent（`#EXTVLCOPT` 行），Rove、TVBox、VLC 都认。

## 重要：验活看网络位置

验活结果取决于跑脚本的机器在哪：

- 在境外服务器上跑，国内台很多会被地域锁或连不上，测出来「死」的，
  在你家宽带上可能好好的。
- 反过来，美国/英国的台在国内测可能全是地域锁。

所以脚本对 403 只降权不删除。并发开太高同样会误杀：实测 64 并发 + 6 秒超时
能把大半活台挤成超时死链，所以默认 24 并发、超时类死链还会降并发重试一轮。想要最贴合你家网络的结果，
就把脚本放在家里能跑 Python 的机器（电脑/软路由/NAS）上定时跑。

## 定时自动更新

Linux / 软路由 crontab，每天凌晨 4 点跑一轮常用国家：

```cron
0 4 * * * cd /path/to/live-source-crawler && python3 live_crawler.py --countries cn,hk,tw,us,uk,jp,kr --out output >> crawler.log 2>&1
```

或者放 GitHub Actions 里定时跑、把 `output/` 推到仓库，
Rove 里订阅仓库的 raw 链接即可（注意 GitHub 机器在境外，
验活结果对国内台不准，那种情况建议 `--no-check` 只做抓取分类）。

## 参数一览

```
--countries   只抓这些国家，逗号分隔；不填=全部
--seed        额外种子 m3u（网址或本地文件），可重复
--seeds-file  种子清单文件，一行一个
--no-cn-seeds 不加内置国内种子源
--cn-ipv6     额外加国内 IPv6 种子源
--keep-paid   保留付费分组频道
--max-lines   同一台名最多保留几条线路，0=不限
--no-check    不验活
--workers     验活并发，默认 24（太高会把活台挤成超时误判）
--timeout     单次请求超时秒，默认 10
--retries     超时类死链降并发重试轮数，默认 1
--limit       每国最多条数，0=不限
--insecure    验活忽略证书错误
--out         输出目录，默认 output
```
