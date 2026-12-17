#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""相場予想ノートの水準と、いまの価格を照らし合わせるサイン表示ツール（私的な学習用）

- 水準と文言は levels.json に置く（このファイルには書かない。levels.json は git 管理外）。
- 価格は公開データ: Yahoo Finance（NQ=F / GC=F の日足）と gold-api.com（金現物の現在値）。
- 金のローソク足は「金先物 − いまの先物と現物の差」で作る近似。判定は現物の現在値で行う。
- 標準ライブラリのみ。  python3 parfait_sign.py            → out/dashboard.html を作る
                        python3 parfait_sign.py --test     → 帯の境界の判定テスト
"""
import json, os, re, sys, time, html, urllib.request, urllib.parse, concurrent.futures, datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
LEVELS = os.path.join(HERE, "levels.json")
OUT = os.path.join(HERE, "out", "dashboard.html")
UA = {"User-Agent": "Mozilla/5.0 (Macintosh) parfait-sign"}
BARS = 130          # チャートに出す日足の本数（約6か月）
PIVOT_K = 3         # スイング判定: 前後3本より高い（安い）足
JST = dt.timezone(dt.timedelta(hours=9))
NY = dt.timezone(dt.timedelta(hours=-5))


# ---------- 取得 ----------
def _get(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def yahoo_daily(symbol):
    """日足と現在値を返す。bars = [(date, o, h, l, c), ...]"""
    j = _get("https://query1.finance.yahoo.com/v8/finance/chart/%s?range=1y&interval=1d" % symbol.replace("=", "%3D"))
    res = j["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    off = res["meta"].get("gmtoffset", -18000)
    bars = []
    pt_meta = int(res["meta"]["regularMarketTime"])
    for i, ts in enumerate(res["timestamp"]):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        if ts == pt_meta:      # いま動いている足。先物は18時（NY）から翌営業日の足になる
            t = dt.datetime.utcfromtimestamp(ts + off)
            d = t.date() + dt.timedelta(days=1) if t.hour >= 17 else t.date()
            if bars and d <= bars[-1][0]:
                d = bars[-1][0] + dt.timedelta(days=1)
        else:                  # 確定足の時刻は取引日の0時（NY）。夏時間のずれを吸収するため3時間足す
            d = dt.datetime.utcfromtimestamp(ts + off + 10800).date()
        bars.append((d, float(o), float(h), float(l), float(c)))
        last_ts = ts
    m = res["meta"]
    pt = int(m["regularMarketTime"])
    # 最後の足が「いま動いている足」かどうか（時刻が現在値の時刻と同じで、30分以内）
    # Yahooは動いている足の時刻を「現在値の時刻」で返すことも「取引日の始まり」で返すこともある。
    # 現在値の時刻がその足の取引日の中にあり、取引時間がまだ終わっていなければ未確定とみなす
    end = ((m.get("currentTradingPeriod") or {}).get("regular") or {}).get("end")
    open_now = (time.time() < end) if end else (time.time() - pt < 1800)
    live = bool(bars) and 0 <= pt - last_ts < 86400 and open_now and time.time() - pt < 3600
    return {"bars": bars, "price": float(m["regularMarketPrice"]), "ptime": pt, "live": live}


def gold_spot():
    j = _get("https://api.gold-api.com/price/XAU")
    t = dt.datetime.strptime(j["updatedAt"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    return float(j["price"]), int(t.timestamp())


def load_asset(a):
    """{'bars','price','ptime','note'} を返す。失敗時は {'error': ...}"""
    try:
        y = yahoo_daily(a["symbol"])
        if len(y["bars"]) < 30:
            raise RuntimeError("日足が足りない")
        if a["source"] == "gold":
            spot, st = gold_spot()
            basis = y["price"] - spot
            if abs(basis) > spot * 0.03:
                raise RuntimeError("先物と現物の差が大きすぎる（%.1f）" % basis)
            y["bars"] = [(d, o - basis, h - basis, l - basis, c - basis) for d, o, h, l, c in y["bars"]]
            y["note"] = ("現在値は金現物（gold-api.com）。ローソク足・高値・安値は、金先物（GC=F）から"
                         "いまの先物と現物の差 %+.1f ドルを引いた近似で、XAUUSDの実際の足とは少しずれる。" % basis)
            y["fut_price"], y["fut_time"] = y["price"], y["ptime"]
            y["price"], y["ptime"] = spot, st
        else:
            y["note"] = "価格はYahoo Finance（NQ=F、10分ほど遅れることがある）。"
        return y
    except Exception as e:  # noqa
        return {"error": "%s: %s" % (type(e).__name__, e)}


# ---------- 計算 ----------
def pivots(bars, k=PIVOT_K):
    """確定したスイングの高値・安値。 [(index, price)], [(index, price)]"""
    hi, lo = [], []
    for i in range(k, len(bars) - k):
        h, l = bars[i][2], bars[i][3]
        if all(h > bars[j][2] for j in range(i - k, i + k + 1) if j != i):
            hi.append((i, h))
        if all(l < bars[j][3] for j in range(i - k, i + k + 1) if j != i):
            lo.append((i, l))
    return hi, lo


def five_points(bars, price):
    hs, ls = pivots(bars)
    ih = max(range(len(bars)), key=lambda i: bars[i][2])
    il = min(range(len(bars)), key=lambda i: bars[i][3])
    return {
        "high": (ih, bars[ih][2]), "low": (il, bars[il][3]),
        "rhigh": hs[-1] if hs else None, "rlow": ls[-1] if ls else None,
        "price": price,
    }


def find_zone(zones, p):
    for z in zones:
        lo = z["min"] if z["min"] is not None else float("-inf")
        hi = z["max"] if z["max"] is not None else float("inf")
        if lo <= p < hi:
            return z
    return None


def run_check(c, bars, live=False):
    """本ツール独自の足の判定。確定した日足だけで判定する。(該当?, 説明) を返す"""
    b = bars[:-1] if live else bars
    if len(b) < 6:
        return None, "日足が足りない"
    ok, why = _check(c, b)
    if live:
        d, o, h, l, cl = bars[-1]
        why += "。今日（%d/%d）はまだ取引の途中で、いまのところ%s（確定前）" % (d.month, d.day, "下げている" if cl < o else ("上げている" if cl > o else "変わらず"))
    return ok, why


def _check(c, b):
    d, o, h, l, cl = b[-1]
    ph = b[-2][2]
    tag = "%d/%d" % (d.month, d.day)
    bull, bear = cl > o, cl < o
    if c["type"] == "reject_above":
        touched = any(x[2] >= c["level"] for x in b[-5:])
        if not touched:
            return False, "この5日間、%s に届いた日はない" % fmt(c["level"])
        return (bear, "%s は%s（始値 %s → 終値 %s）" % (tag, "下げて終わった" if bear else ("上げて終わった" if bull else "変わらず"), fmt(o), fmt(cl)))
    if c["type"] == "rebound_in_band":
        if not (l <= c["hi"]):
            return False, "%s の安値は %s で、この価格帯（%s 以下）に入っていない" % (tag, fmt(l), fmt(c["hi"]))
        ok = bull and cl > ph
        return ok, "%s の安値は %s。%s" % (tag, fmt(l), "上げて終わり、前の日の高値も超えた" if ok else "前の日の高値を超えて終わる形にはなっていない")
    if c["type"] == "rebound_below":
        if not any(x[3] < c["level"] for x in b[-5:]):
            return False, "この5日間、%s を下回った日はない" % fmt(c["level"])
        ok = bull and cl > ph
        return ok, "%s は%s" % (tag, "上げて終わり、前の日の高値も超えた" if ok else "前の日の高値を超えて終わる形にはなっていない")
    return None, "未対応の判定"


def fmt(v, dec=0):
    return ("{:,.%df}" % dec).format(v)


def nearest(a, p):
    """いまの値のすぐ上・すぐ下にある記事の水準"""
    pts = [(l["v"], l["label"]) for l in a["lines"]]
    for b in a["bands"]:
        pts += [(b["lo"], b["label"] + "の下端"), (b["hi"], b["label"] + "の上端")]
    up = sorted([x for x in pts if x[0] > p])
    dn = sorted([x for x in pts if x[0] <= p], reverse=True)
    return (up[0] if up else None), (dn[0] if dn else None)


# ---------- 描画 ----------
TONE = {"sell": ("#B42318", "#FDECEA", "売りを警戒する場面"), "watch": ("#B54708", "#FFF4E0", "条件つきで動く場面"),
        "wait": ("#344054", "#EEF2F6", "待つ場面"), "buy": ("#067647", "#E3F6EC", "買いを考える場面"),
        "alert": ("#6941C6", "#F1ECFB", "記事に書かれていない場面")}
KEYS = [("high", "高値", "#C01048"), ("rhigh", "直近高値", "#DC6803"), ("price", "現在価格", "#101828"),
        ("rlow", "直近安値", "#0E9384"), ("low", "安値", "#175CD3")]


def spread(items, gap, lo, hi):
    """ラベルの縦位置を重ならないようにずらす。items=[(y, ...)] → 新しい y のリスト"""
    order = sorted(range(len(items)), key=lambda i: items[i])
    ys = [items[i] for i in order]
    for i in range(1, len(ys)):
        if ys[i] - ys[i - 1] < gap:
            ys[i] = ys[i - 1] + gap
    over = ys[-1] - hi if ys else 0
    if over > 0:
        ys[-1] -= over
        for i in range(len(ys) - 2, -1, -1):
            if ys[i + 1] - ys[i] < gap:
                ys[i] = ys[i + 1] - gap
    out = [0] * len(items)
    for k, i in enumerate(order):
        out[i] = max(lo, ys[k])
    return out


def chart_svg(a, data, fp):
    bars = data["bars"][-BARS:]
    base = len(data["bars"]) - len(bars)
    dec = a["decimals"]
    W, H = 1224, 500
    L, R, T, B = 262, 214, 22, 34
    pw, ph = W - L - R, H - T - B
    lo = min(b[3] for b in bars); hi = max(b[2] for b in bars)
    lo, hi = min(lo, fp["price"]), max(hi, fp["price"])
    wl, wh = lo * 0.9, hi * 1.06
    vis_lines = [l for l in a["lines"] if wl <= l["v"] <= wh]
    vis_bands = [b for b in a["bands"] if wl <= b["lo"] and b["hi"] <= wh]
    vals = [lo, hi] + [l["v"] for l in vis_lines] + [x for b in vis_bands for x in (b["lo"], b["hi"])]
    y0, y1 = min(vals), max(vals)
    pad = (y1 - y0) * 0.05
    y0, y1 = y0 - pad, y1 + pad
    Y = lambda v: T + (y1 - v) / (y1 - y0) * ph
    n = len(bars)
    step = pw / (n + 3)
    X = lambda i: L + step * (i + 0.5)
    s = ['<svg viewBox="0 0 %d %d" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="%s 日足">' % (W, H, html.escape(a["name"]))]
    s.append('<rect x="%d" y="%d" width="%d" height="%d" fill="#fff" stroke="#D0D5DD"/>' % (L, T, pw, ph))
    # 月の目盛り
    for i, b in enumerate(bars):
        if i and b[0].month != bars[i - 1][0].month:
            s.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="#EAECF0"/>' % (X(i) - step / 2, T, X(i) - step / 2, T + ph))
            s.append('<text x="%.1f" y="%d" font-size="13" fill="#475467">%d月</text>' % (X(i), H - 12, b[0].month))
    # 記事の帯・線（左側にラベル）
    col = {"sell": "#D92D20", "buy": "#079455", "ref": "#667085"}
    lab = []
    for b in vis_bands:
        c = col[b["kind"]]
        s.append('<rect x="%d" y="%.1f" width="%d" height="%.1f" fill="%s" opacity="0.13"/>' % (L, Y(b["hi"]), pw, max(2, Y(b["lo"]) - Y(b["hi"])), c))
        lab.append(((Y(b["hi"]) + Y(b["lo"])) / 2, "%s %s〜%s" % (b["label"], fmt(b["lo"], dec), fmt(b["hi"], dec)), c))
    for l in vis_lines:
        c = col[l["kind"]]
        s.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="%s" stroke-width="1" stroke-dasharray="2 4"/>' % (L, Y(l["v"]), L + pw, Y(l["v"]), c))
        lab.append((Y(l["v"]), "%s %s" % (l["label"], fmt(l["v"], dec)), c))
    if lab:
        ys = spread([x[0] for x in lab], 15, T + 8, T + ph - 4)
        for (yy, text, c), ny in zip(lab, ys):
            s.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="%s" stroke-width="0.8"/>' % (L - 8, ny, L, yy, c))
            s.append('<text x="%d" y="%.1f" font-size="12" text-anchor="end" fill="%s">%s</text>' % (L - 11, ny + 4, c, html.escape(text)))
    # ローソク足
    bw = max(2.0, step * 0.62)
    for i, (d, o, h, l, c) in enumerate(bars):
        up = c >= o
        colr = "#12B76A" if up else "#F04438"
        s.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s"/>' % (X(i), Y(h), X(i), Y(l), colr))
        s.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/>' % (X(i) - bw / 2, Y(max(o, c)), bw, max(1, abs(Y(o) - Y(c))), colr))
    # 5つの値（右側にラベル）
    rl = []
    for key, name, c in KEYS:
        v = fp[key]
        if v is None:
            continue
        if key == "price":
            val, xi, when = v, n - 1, ""
        else:
            idx, val = v
            xi = idx - base
            d = data["bars"][idx][0]
            when = "（%d/%d）" % (d.month, d.day)
        yy = Y(val)
        x_from = X(max(xi, 0)) if key != "price" else L
        dash = ' stroke-dasharray="7 4"' if key in ("rhigh", "rlow") else ""
        s.append('<line x1="%.1f" y1="%.1f" x2="%d" y2="%.1f" stroke="%s" stroke-width="%s"%s/>' % (x_from, yy, L + pw, yy, c, "2" if key == "price" else "1.6", dash))
        if key != "price" and xi >= 0:
            s.append('<circle cx="%.1f" cy="%.1f" r="4.5" fill="#fff" stroke="%s" stroke-width="2"/>' % (X(xi), yy, c))
        rl.append((yy, name, fmt(val, dec), when, c, key))
    ys = spread([x[0] for x in rl], 24, T + 10, T + ph - 6)
    for (yy, name, val, when, c, key), ny in zip(rl, ys):
        s.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="%s"/>' % (L + pw, yy, L + pw + 8, ny, c))
        if key == "price":
            s.append('<rect x="%d" y="%.1f" width="198" height="22" rx="4" fill="%s"/>' % (L + pw + 8, ny - 11, c))
            s.append('<text x="%d" y="%.1f" font-size="13.5" font-weight="700" fill="#fff">%s　%s</text>' % (L + pw + 15, ny + 5, name, val))
        else:
            s.append('<text x="%d" y="%.1f" font-size="13.5" font-weight="700" fill="%s">%s　%s<tspan font-weight="400" font-size="12" fill="#475467">%s</tspan></text>' % (L + pw + 12, ny + 5, c, name, val, when))
    s.append('</svg>')
    return "".join(s)


CSS = """
:root{color-scheme:light}
*{box-sizing:border-box}
body{margin:0;background:#F5F7FA;color:#101828;font-family:-apple-system,"Hiragino Sans","Hiragino Kaku Gothic ProN","Noto Sans JP",sans-serif;line-height:1.7;font-size:16px}
.wrap{max-width:1240px;margin:0 auto;padding:28px 24px 56px}
h1{font-size:28px;margin:0 0 4px;letter-spacing:.02em}
.sub{color:#475467;font-size:14px;margin:0 0 20px}
.card{background:#fff;border:1px solid #D0D5DD;border-radius:10px;padding:22px 24px;margin:0 0 20px}
h2{font-size:21px;margin:0 0 4px}
h3{font-size:15px;margin:18px 0 6px;color:#344054}
.meta{color:#475467;font-size:13px;margin:0 0 12px}
.quote{background:#FFF7D6;border-left:6px solid #F5B301;padding:12px 16px;font-size:19px;font-weight:700;border-radius:4px}
.quote small{display:block;font-weight:400;font-size:13px;color:#475467}
.quote b{color:#B54708}
ul.sum{margin:12px 0 0;padding:12px 16px 12px 34px;background:#F2F6FF;border-radius:8px;font-size:16px;line-height:1.75}
ul.sum li{margin:2px 0}
ul.sum b{color:#1D4ED8}
.fc2{margin:14px 0 0}
.fcrow{display:grid;grid-template-columns:138px 1fr;gap:16px;padding:12px 0;border-top:1px solid #EAECF0;align-items:start}
.fck{font-weight:700;font-size:14px;padding:5px 8px;border-radius:8px;text-align:center;line-height:1.4}
.fcrow ul{margin:0;padding-left:1.15em}
.fcrow li{margin:3px 0;line-height:1.7;font-size:15.5px;color:#1D2939}
.fcrow li::marker{color:#98A2B3}
.t-buy .fck{background:#E3F6EC;color:#067647}.t-buy b{color:#067647}
.t-sell .fck{background:#FDECEC;color:#B42318}.t-sell b{color:#B42318}
.t-wait .fck{background:#EEF2F6;color:#344054}.t-wait b{color:#101828;background:linear-gradient(transparent 62%,#FFE58A 62%)}
.t-info .fck{background:#E8F0FE;color:#1D4ED8}.t-info b{color:#1D4ED8}
.src{color:#667085;font-size:12px;font-weight:400;white-space:nowrap}
dl.fc{display:grid;grid-template-columns:120px 1fr;gap:6px 16px;margin:16px 0 0}
dl.fc dt{font-weight:700;color:#1D4ED8}
dl.fc dd{margin:0}
.sign{border-radius:8px;padding:16px 18px;margin:12px 0;border-left:8px solid}
.sign .tag{font-size:13px;font-weight:700;letter-spacing:.06em}
.sign .where{font-size:20px;font-weight:700;margin:2px 0 6px}
.sign .act{font-size:16px}
.five{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin:14px 0 6px}
.five div{border:1px solid #D0D5DD;border-top:4px solid;border-radius:6px;padding:8px 12px;background:#fff}
.five b{display:block;font-size:13px}
.five span{font-size:22px;font-weight:700;font-variant-numeric:tabular-nums}
.five small{display:block;color:#475467;font-size:12px}
.near{font-size:15px;margin:6px 0}
.near b{font-variant-numeric:tabular-nums}
table.chk{border-collapse:collapse;width:100%;font-size:14.5px}
table.chk td{border-top:1px solid #EAECF0;padding:7px 8px;vertical-align:top}
.yes{color:#067647;font-weight:700;white-space:nowrap}.no{color:#475467;font-weight:700;white-space:nowrap}
ul{margin:6px 0 0;padding-left:1.3em}li{margin:2px 0;font-size:14.5px}
.note{color:#475467;font-size:13px;margin:8px 0 0}
.err{background:#FDECEA;border-left:8px solid #B42318;padding:14px 18px;border-radius:8px;font-weight:700}
svg{width:100%;height:auto;display:block;margin-top:8px}
.foot{color:#475467;font-size:13px}
table.tk{border-collapse:collapse;width:100%;font-size:15px}
table.tk th{text-align:left;font-size:13px;color:#475467;border-bottom:2px solid #D0D5DD;padding:6px 8px}
table.tk td{border-top:1px solid #EAECF0;padding:8px;vertical-align:middle}
table.tk small{display:block;color:#475467;font-size:12px}
table.tk .num{font-variant-numeric:tabular-nums;font-weight:700}
table.cv th small{display:inline;margin-left:4px;font-weight:400}
table.cv th{white-space:nowrap}
table.cv td.num,table.cv th:nth-child(n+3){text-align:right;white-space:nowrap}
table.cv th:first-child,table.cv td:first-child{text-align:right}
tr.cv-buy td:first-child,tr.cv-buy td:nth-child(2){color:#067647}
tr.cv-sell td:first-child,tr.cv-sell td:nth-child(2){color:#B42318}
tr.cv-ref td:nth-child(2){color:#475467}
tr.cv-now td{background:#FFF7D6;font-weight:700}
dl.ru{grid-template-columns:150px 1fr}
.scroll{overflow-x:auto}
@media (max-width:700px){
.wrap{padding:16px 12px 40px}
h1{font-size:22px}h2{font-size:19px}
.card{padding:16px 14px}
.quote{font-size:17px}
dl.fc,dl.ru{grid-template-columns:1fr;gap:0}
dl.fc dt{margin-top:10px}
.fcrow{grid-template-columns:1fr;gap:6px;padding:10px 0}
.fck{justify-self:start;padding:3px 10px}
ul.sum{font-size:15px}
.five{grid-template-columns:repeat(2,1fr)}
.sign .where{font-size:18px}
table.tk{min-width:560px}
table.chk td{padding:6px 4px}
table.wt{min-width:0;font-size:13px}table.wt th,table.wt td{padding:7px 3px}
table.wt th small{display:block;margin:0;font-size:10.5px}
}
.pill{display:inline-block;padding:2px 12px;border-radius:999px;font-weight:700;font-size:14px;white-space:nowrap}
"""


def asset_html(a, data, now):
    e = html.escape
    out = ['<section class="card"><h2>%s</h2>' % e(a["name"])]
    if "error" in data:
        out.append('<p class="meta">TradingView：%s</p><div class="err">価格を取得できなかったため、サインは表示しない。<br><small>%s</small></div></section>' % (e(a["tv"]), e(data["error"])))
        return "".join(out)
    dec = a["decimals"]
    p = data["price"]
    fp = five_points(data["bars"][-BARS:], p)
    off = len(data["bars"]) - len(data["bars"][-BARS:])
    for k in ("high", "low", "rhigh", "rlow"):
        if fp[k]:
            fp[k] = (fp[k][0] + off, fp[k][1])
    pt = dt.datetime.fromtimestamp(data["ptime"], JST)
    age = (now - pt).total_seconds() / 60
    out.append('<p class="meta">TradingView：%s　｜　現在価格の時刻：%s（日本時間、%s）</p>' % (
        e(a["tv"]), pt.strftime("%m/%d %H:%M"), "%d分前" % age if age < 120 else "%.0f時間前。市場が閉まっている可能性" % (age / 60)))
    z = find_zone(a["zones"], p)
    if z:
        fg, bg, tag = TONE[z["tone"]]
        out.append('<div class="sign" style="background:%s;border-color:%s"><div class="tag" style="color:%s">いまの場所：%s</div>'
                   '<div class="where">%s</div><div class="act"><b>記事に書かれた対応</b>　%s</div></div>' % (bg, fg, fg, e(tag), e(z["name"]), e(z["action"])))
    up, dn = nearest(a, p)
    bits = []
    if up:
        bits.append('上は <b>%s</b>（%s）まで <b>%+.1f%%</b>' % (fmt(up[0], dec), e(up[1]), (up[0] / p - 1) * 100))
    if dn:
        bits.append('下は <b>%s</b>（%s）まで <b>%+.1f%%</b>' % (fmt(dn[0], dec), e(dn[1]), (dn[0] / p - 1) * 100))
    out.append('<p class="near">記事に出てくる数字のうち、いちばん近いもの：%s</p>' % "　／　".join(bits))
    out.append('<div class="five">')
    desc = {"high": "表示期間でいちばん高い値", "rhigh": "いちばん新しい山", "price": "", "rlow": "いちばん新しい谷", "low": "表示期間でいちばん安い値"}
    for key, name, c in KEYS:
        v = fp[key]
        if key == "price":
            out.append('<div style="border-top-color:%s"><b style="color:%s">%s</b><span>%s</span><small>%s</small></div>' % (c, c, name, fmt(v, dec), pt.strftime("%m/%d %H:%M 時点")))
        elif v is None:
            out.append('<div style="border-top-color:%s"><b style="color:%s">%s</b><span>—</span><small>該当なし</small></div>' % (c, c, name))
        else:
            d = data["bars"][v[0]][0]
            out.append('<div style="border-top-color:%s"><b style="color:%s">%s</b><span>%s</span><small>%d/%d　%s　いまから%+.1f%%</small></div>' % (
                c, c, name, fmt(v[1], dec), d.month, d.day, desc[key], (v[1] / p - 1) * 100))
    out.append('</div>')
    out.append('<div class="scroll">' + chart_svg(a, data, fp) + '</div>')
    b0, b1 = data["bars"][-BARS:][0][0], data["bars"][-1][0]
    out.append('<p class="note">1日ごとの値動き %d日ぶん（%d/%d/%d〜%d/%d）。左の文字は記事に出てくる数字、右の文字はこのツールが価格から計算した5つの値。'
               '直近高値・直近安値は、前後%d日より高い（安い）日のうち、いちばん新しいもの。%s</p>' % (
                   len(data["bars"][-BARS:]), b0.year, b0.month, b0.day, b1.month, b1.day, PIVOT_K, e(data.get("note", ""))))
    if a.get("checks"):
        out.append('<h3>値動きの確認（このツールが日ごとの値動きから機械的に判定。記事の判断そのものではない）</h3><table class="chk">')
        for c in a["checks"]:
            ok, why = run_check(c, data["bars"], data.get("live", False))
            out.append('<tr><td style="width:44%%">%s</td><td style="width:9%%" class="%s">%s</td><td>%s</td></tr>' % (
                e(c["label"]), "yes" if ok else "no", "はい" if ok else ("いいえ" if ok is False else "不明"), e(why)))
        out.append('</table>')
    if a.get("always"):
        out.append('<h3>価格では判定できない条件・注意</h3><ul>%s</ul>' % "".join("<li>%s</li>" % e(x) for x in a["always"]))
    out.append('</section>')
    return "".join(out)


# ---------- 銘柄ごとのサイン ----------
SIG = {"buy": ("買い", "#067647", "#E3F6EC"), "sell": ("売り", "#B42318", "#FDECEA"),
       "wait": ("待ち", "#344054", "#EEF2F6"), "none": ("—", "#667085", "#F2F4F7"), "na": ("取得不可", "#6941C6", "#F1ECFB")}


def quote(symbol):
    j = _get("https://query1.finance.yahoo.com/v8/finance/chart/%s?range=5d&interval=1d" % urllib.parse.quote(symbol), timeout=12)
    return float(j["chart"]["result"][0]["meta"]["regularMarketPrice"])


def load_quotes(cfg):
    syms = [t["sym"] for t in cfg.get("tickers", [])]
    out = {}

    def one(s):
        try:
            return s, quote(s)
        except Exception:
            return s, None
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for s, v in ex.map(one, syms):
            out[s] = v
    return out


def rule_sign(t, price):
    """個別の値段で判定する銘柄。(sig, text)"""
    for r in t.get("rules", []):
        if r.get("max") is not None and price <= r["max"]:
            return r["sig"], r["text"]
        if r.get("min") is not None and price >= r["min"]:
            return r["sig"], r["text"]
    return t.get("sig", "wait"), t["wait"]


def ticker_rows(cfg, datas, quotes):
    """[{sym,name,desc,price,sig,label,text,by}]"""
    by_key = {a["key"]: (a, d) for a, d in zip(cfg["assets"], datas)}
    rows = []
    for t in cfg.get("tickers", []):
        price = quotes.get(t["sym"])
        row = {"sym": t["sym"], "name": t["name"], "desc": t["desc"], "price": price, "by": ""}
        if t.get("basis"):
            a, d = by_key[t["basis"]]
            row["by"] = "NASDAQ100先物の値段で判定" if t["basis"] == "nq" else "金の値段で判定"
            if "error" in d:
                row["sig"], row["text"] = "na", "もとになる価格を取得できない"
            else:
                z = find_zone(a["zones"], d["price"])
                row["sig"], row["text"] = z["sig"][t["kind"]], z["sig_text"][t["kind"]]
        elif price is None:
            row["sig"], row["text"] = "na", "価格を取得できない"
        else:
            row["sig"], row["text"] = rule_sign(t, price)
        row["label"] = SIG[row["sig"]][0]
        rows.append(row)
    return rows


def tickers_html(cfg, rows):
    e = html.escape
    out = ['<section class="card"><h2>%s</h2><p class="meta">%s</p><div class="scroll"><table class="tk"><tr><th>銘柄</th><th>現在値</th><th>サイン</th><th>記事の条件</th></tr>' % (
        e(cfg.get("tickers_title", "銘柄のサイン")), e(cfg.get("tickers_note", "")))]
    for r in rows:
        lab, fg, bg = SIG[r["sig"]]
        pr = "—" if r["price"] is None else fmt(r["price"], 0 if r["price"] >= 1000 else 2)
        out.append('<tr><td><b>%s</b><small>%s</small></td><td class="num">%s</td><td><span class="pill" style="color:%s;background:%s">%s</span></td><td>%s%s</td></tr>' % (
            e(r["name"]), e(r["desc"]), pr, fg, bg, lab, e(r["text"]), ('<small>%s</small>' % e(r["by"])) if r["by"] else ""))
    out.append('</table></div></section>')
    return "".join(out)


# ---------- 先物の目安を、銘柄の値段に直す（目安の数字と銘柄は levels.json の convert） ----------
def conv_price(level, etf, nq, mult=1):
    """先物が nq のとき銘柄が etf だった。先物が level になったときの銘柄の値段。mult=2・3 は「いまから一気に動いた場合」の目安"""
    return etf * (1 + mult * (level / nq - 1))


def _bars5(symbol):
    j = _get("https://query1.finance.yahoo.com/v8/finance/chart/%s?range=5d&interval=5m" % symbol.replace("=", "%3D"))
    r = j["chart"]["result"][0]
    return {t: c for t, c in zip(r["timestamp"], r["indicators"]["quote"][0]["close"]) if c}


def load_conv(cfg):
    """先物と各銘柄の5分足を取り、両方に値がある最後の時刻の値段を組にして返す。{sym: (銘柄の値段, 先物の値段, 時刻)}"""
    cv = cfg.get("convert")
    if not cv:
        return None
    syms = [x["sym"] for x in cv["symbols"]]
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        got = list(ex.map(_bars5, [cv.get("base", "NQ=F")] + syms))
    nq, out = got[0], {}
    for sym, q in zip(syms, got[1:]):
        ts = sorted(set(q) & set(nq))
        if ts:
            out[sym] = (q[ts[-1]], nq[ts[-1]], ts[-1])
    return out or None


def conv_html(cfg, conv, nq_now):
    cv = cfg["convert"]; e = html.escape
    cols = [x for x in cv["symbols"] if x["sym"] in conv]
    if not cols:
        return ""
    t0 = max(v[2] for v in conv.values())
    when = dt.datetime.fromtimestamp(t0, JST).strftime("%m/%d %H:%M")
    out = ['<section class="card"><h2>%s</h2><p class="meta">%s　換算のもとにした値段：%s（日本時間）の先物 %s と、同じ時刻の各銘柄。</p>'
           '<div class="scroll"><table class="tk cv"><tr><th>先物の目安</th><th>意味</th><th>いまとの差</th>%s</tr>' % (
               e(cv["title"]), e(cv["note"]), when, fmt(conv[cols[0]["sym"]][1]),
               "".join("<th>%s%s</th>" % (e(x["name"]), "<small>目安</small>" if x.get("mult", 1) != 1 else "") for x in cols))]
    rows = [(float(v), lab, kind) for v, lab, kind in cv["levels"]] + [(float(nq_now), "いまの先物の値段", "now")]
    for v, lab, kind in sorted(rows, reverse=True):
        diff = "—" if kind == "now" else "%+.1f%%" % ((v / nq_now - 1) * 100)
        out.append('<tr class="cv-%s"><td class="num">%s</td><td>%s</td><td class="num">%s</td>%s</tr>' % (
            kind if kind in ("buy", "sell", "now") else "ref", fmt(v), e(lab), diff,
            "".join('<td class="num">%s</td>' % (lambda pr, x=x: fmt(pr, x.get("dec", 1)) if pr > 0 else "—")(conv_price(v, conv[x["sym"]][0], conv[x["sym"]][1], x.get("mult", 1))) for x in cols)))
    out.append('</table></div><p class="meta" style="margin:10px 0 0">%s</p></section>' % e(cv.get("foot", "")))
    return "".join(out)


# ---------- 損切り・利食いルール（文言と段階は levels.json） ----------
# ---------- 参考の目安（売買のサインは出さない。対象と数字は levels.json の watch） ----------
def watch_side(price, level):
    return "上" if price > level else "下" if price < level else "ちょうど"


def load_watch(w):
    """[{'name','price','ptime','ended'} または {'name','error'}] を contracts の順に返す"""
    def one(c):
        try:
            m = _get("https://query1.finance.yahoo.com/v8/finance/chart/%s?range=5d&interval=1d" % urllib.parse.quote(c["sym"]), timeout=12)["chart"]["result"][0]["meta"]
            ended = bool(c.get("until")) and dt.datetime.now(JST) >= dt.datetime.strptime(c["until"], "%Y-%m-%d %H:%M").replace(tzinfo=JST)
            return {"name": c["name"], "price": float(m["regularMarketPrice"]), "ptime": int(m["regularMarketTime"]), "ended": ended}
        except Exception as ex:
            return {"name": c["name"], "error": type(ex).__name__}
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        return list(ex.map(one, w["contracts"]))


def watch_html(w, got):
    e = html.escape

    def head(g):
        if "error" in g:
            return "<th>%s<small>取得できない</small></th>" % e(g["name"])
        t = dt.datetime.fromtimestamp(g["ptime"], JST).strftime("%m/%d %H:%M")
        return "<th>%s<small>%s</small></th>" % (e(g["name"]), "取引終了" if g["ended"] else t)

    def cell(g, v):
        if "error" in g or g["ended"]:
            return '<td class="num">—</td>'
        return '<td class="num">%s %+.1f%%</td>' % (watch_side(g["price"], v), (g["price"] / v - 1) * 100)
    out = ['<section class="card"><h2>%s</h2><p class="meta">%s</p><div class="scroll"><table class="tk cv wt"><tr><th>目安</th><th>意味</th>%s</tr>' % (
        e(w["title"]), e(w["note"]), "".join(head(g) for g in got))]
    out.append('<tr class="cv-now"><td class="num">—</td><td>いまの値段</td>%s</tr>' % "".join(
        '<td class="num">%s</td>' % ("—" if "error" in g else fmt(g["price"], w.get("decimals", 0))) for g in got))
    for v, lab in sorted(w["levels"], reverse=True):
        out.append('<tr class="cv-ref"><td class="num">%s</td><td>%s</td>%s</tr>' % (fmt(v), e(lab), "".join(cell(g, v) for g in got)))
    out.append('</table></div><ul>%s</ul></section>' % "".join("<li>%s</li>" % rich(x) for x in w.get("foot", [])))
    return "".join(out)


def high_since(symbol, rng):
    j = _get("https://query1.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=1d" % (urllib.parse.quote(symbol), rng), timeout=12)
    r = j["chart"]["result"][0]
    hs = [h for h in r["indicators"]["quote"][0]["high"] if h is not None]
    return max(hs + [float(r["meta"]["regularMarketPrice"])])


def trail_stage(steps, drop):
    """drop: 高値からの下落率（%、正の数）。届いている段階の数"""
    return sum(1 for x in steps if drop >= x)


def trail_rows(cfg, quotes):
    ru = cfg.get("rules") or {}
    ts = [t for t in cfg.get("tickers", []) if t.get("trail")]
    steps = ru.get("trail_steps", [])

    def one(t):
        row = {"name": t["name"], "desc": t["desc"], "price": quotes.get(t["sym"]), "high": None, "drop": None, "stage": 0}
        try:
            if row["price"] is not None:
                row["high"] = max(high_since(t["sym"], ru.get("trail_range", "3mo")), row["price"])
                row["drop"] = (row["high"] - row["price"]) / row["high"] * 100
                row["stage"] = trail_stage(steps, row["drop"])
        except Exception:
            pass
        return row
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        return list(ex.map(one, ts))


def rules_html(cfg, quotes):
    ru = cfg.get("rules")
    if not ru:
        return ""
    e = html.escape
    steps = ru.get("trail_steps", [])
    out = ['<section class="card"><h2>%s</h2><p class="meta">%s</p><dl class="fc ru">%s</dl>' % (
        e(ru["title"]), e(ru.get("note", "")), "".join("<dt>%s</dt><dd>%s</dd>" % (e(k), e(v)) for k, v in ru["items"]))]
    rows = trail_rows(cfg, quotes)
    if rows and steps:
        out.append('<h3>%s</h3><p class="meta">%s</p><div class="scroll"><table class="tk"><tr><th>銘柄</th><th>現在値</th><th>3か月の高値</th><th>高値から</th><th>段階</th></tr>' % (
            e(ru.get("trail_title", "")), e(ru.get("trail_note", ""))))
        f2 = lambda v: fmt(v, 0 if v >= 1000 else 2)
        for r in rows:
            if r["drop"] is None:
                out.append('<tr><td><b>%s</b><small>%s</small></td><td class="num">—</td><td class="num">—</td><td>—</td><td>価格を取得できない</td></tr>' % (e(r["name"]), e(r["desc"])))
                continue
            n = r["stage"]
            if n == 0:
                fg, bg, lab = "#475467", "#F2F4F7", "%d%%までは下がっていない" % steps[0]
            else:
                fg, bg = ("#B54708", "#FFF4E0") if n < len(steps) else ("#B42318", "#FDECEA")
                lab = "%d%%以上下がった（%d段階目）" % (steps[n - 1], n)
            out.append('<tr><td><b>%s</b><small>%s</small></td><td class="num">%s</td><td class="num">%s</td><td class="num">−%.1f%%</td><td><span class="pill" style="color:%s;background:%s">%s</span></td></tr>' % (
                e(r["name"]), e(r["desc"]), f2(r["price"]), f2(r["high"]), r["drop"], fg, bg, lab))
        out.append('</table></div>')
    out.append('</section>')
    return "".join(out)


# ---------- ウィジェット用（小さいチャートとJSON） ----------
MINI = [("high", "高値", "#ff8a80"), ("rhigh", "直近高値", "#ffb74d"), ("price", "現在", "#ffffff"), ("low", "安値", "#7fc8ff")]


def mini_svg(a, data, fp, W=344, H=132, n=90):
    """暗い地のウィジェット用。右に 高値・直近高値・現在・安値 の値を出す"""
    bars = data["bars"][-n:]
    base = len(data["bars"]) - len(bars)
    dec = a["decimals"]
    L, R, T, B = 4, 96, 6, 6
    pw, ph = W - L - R, H - T - B
    vals = [b[3] for b in bars] + [b[2] for b in bars] + [fp["price"]]
    for k in ("high", "rhigh", "low"):
        if fp[k]:
            vals.append(fp[k][1])
    y0, y1 = min(vals), max(vals)
    pad = (y1 - y0) * 0.06 or 1
    y0, y1 = y0 - pad, y1 + pad
    Y = lambda v: T + (y1 - v) / (y1 - y0) * ph
    step = pw / len(bars)
    X = lambda i: L + step * (i + 0.5)
    s = ['<svg viewBox="0 0 %d %d" width="%d" height="%d" xmlns="http://www.w3.org/2000/svg">' % (W, H, W, H)]
    s.append('<rect x="%d" y="%d" width="%d" height="%d" rx="6" fill="rgba(255,255,255,0.06)"/>' % (L, T, pw, ph))
    col = {"sell": "#ff8a80", "buy": "#7ae582"}
    for b in a["bands"]:
        if b["hi"] < y0 or b["lo"] > y1:
            continue
        ya, yb = Y(min(b["hi"], y1)), Y(max(b["lo"], y0))
        s.append('<rect x="%d" y="%.1f" width="%d" height="%.1f" fill="%s" opacity="0.22"/>' % (L, ya, pw, max(1.5, yb - ya), col.get(b["kind"], "#fff")))
    for l in a["lines"]:
        if y0 <= l["v"] <= y1 and l["kind"] in col:
            s.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="%s" stroke-width="0.8" stroke-dasharray="2 3" opacity="0.8"/>' % (L, Y(l["v"]), L + pw, Y(l["v"]), col[l["kind"]]))
    bw = max(1.0, step * 0.6)
    for i, (d, o, h, l, c) in enumerate(bars):
        cc = "#7ae582" if c >= o else "#ff8a80"
        s.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="0.8"/>' % (X(i), Y(h), X(i), Y(l), cc))
        s.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/>' % (X(i) - bw / 2, Y(max(o, c)), bw, max(0.8, abs(Y(o) - Y(c))), cc))
    lab = []
    for key, name, c in MINI:
        v = fp[key]
        if v is None:
            continue
        val = v if key == "price" else v[1]
        xi = 0 if key == "price" else max(0, v[0] - base)
        yy = Y(val)
        dash = ' stroke-dasharray="5 3"' if key == "rhigh" else ""
        s.append('<line x1="%.1f" y1="%.1f" x2="%d" y2="%.1f" stroke="%s" stroke-width="%s"%s/>' % (X(xi) if key != "price" else L, yy, L + pw, yy, c, "1.4" if key == "price" else "1", dash))
        lab.append((yy, name, fmt(val, dec), c))
    ys = spread([x[0] for x in lab], 13, T + 6, T + ph - 3)
    for (yy, name, val, c), ny in zip(lab, ys):
        s.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="%s" stroke-width="0.7"/>' % (L + pw, yy, L + pw + 5, ny, c))
        s.append('<text x="%d" y="%.1f" font-size="10.5" font-weight="700" fill="%s" font-family="-apple-system,Hiragino Sans,sans-serif">%s %s</text>' % (L + pw + 7, ny + 3.6, c, name, val))
    s.append('</svg>')
    return "".join(s)


ICLOUD = os.path.expanduser("~/Library/Mobile Documents/iCloud~dk~simonbs~Scriptable/Documents")


def sync_icloud():
    """iPhoneウィジェット用。水準ファイルを本人のiCloud（Scriptableフォルダ）へ写す。中身が同じなら何もしない"""
    try:
        dst = os.path.join(ICLOUD, "parfait-levels.json")
        if not os.path.isdir(ICLOUD):
            return
        src = open(LEVELS, "rb").read()
        if not os.path.exists(dst) or open(dst, "rb").read() != src:
            with open(dst, "wb") as fh:
                fh.write(src)
        # iPhoneでタップしたときに開く共有ページの行き先（URLと合言葉はコードに書かない）
        au = json.load(open(os.path.join(HERE, "share_auth.json"), encoding="utf-8"))
        if au.get("pages_url") and au.get("pages_password"):
            link = json.dumps({"url": au["pages_url"] + "#k=" + urllib.parse.quote(au["pages_password"], safe="")}).encode()
            d2 = os.path.join(ICLOUD, "parfait-share.json")
            if not os.path.exists(d2) or open(d2, "rb").read() != link:
                with open(d2, "wb") as fh:
                    fh.write(link)
    except Exception:
        pass


def gather(cfg=None):
    sync_icloud()
    cfg = cfg or json.load(open(LEVELS, encoding="utf-8"))
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        fq = ex.submit(load_quotes, cfg)
        datas = list(ex.map(load_asset, cfg["assets"]))
        quotes = fq.result()
    return cfg, datas, quotes


def status(cfg=None, datas=None, quotes=None):
    """ウィジェット用の状態。ダッシュボードと同じ判定を使う"""
    if datas is None:
        cfg, datas, quotes = gather(cfg)
    now = dt.datetime.now(JST)
    out = {"issue": cfg["issue"], "as_of": cfg["as_of"], "updated": now.strftime("%m/%d %H:%M"),
           "headline": cfg["forecast"]["headline"], "points": cfg["forecast"]["points"], "assets": [], "tickers": ticker_rows(cfg, datas, quotes)}
    for a, d in zip(cfg["assets"], datas):
        if "error" in d:
            out["assets"].append({"key": a["key"], "name": a["name"], "error": "価格を取得できない"})
            continue
        bars = d["bars"][-BARS:]
        off = len(d["bars"]) - len(bars)
        fp = five_points(bars, d["price"])
        for k in ("high", "low", "rhigh", "rlow"):
            if fp[k]:
                fp[k] = (fp[k][0] + off, fp[k][1])
        z = find_zone(a["zones"], d["price"])
        pt = dt.datetime.fromtimestamp(d["ptime"], JST)

        def pv(k):
            if not fp[k]:
                return None
            dd = d["bars"][fp[k][0]][0]
            return {"v": fp[k][1], "s": fmt(fp[k][1], a["decimals"]), "d": "%d/%d" % (dd.month, dd.day)}
        out["assets"].append({"key": a["key"], "name": a["name"], "price": d["price"], "price_s": fmt(d["price"], a["decimals"]),
                              "ptime": pt.strftime("%m/%d %H:%M"), "stale": (now - pt).total_seconds() > 7200,
                              "tone": z["tone"], "tag": TONE[z["tone"]][2], "zone": z["name"], "action": z["action"],
                              "high": pv("high"), "rhigh": pv("rhigh"), "rlow": pv("rlow"), "low": pv("low"),
                              "svg": mini_svg(a, d, fp)})
    return out


def rich(text):
    """levels.json の文を画面用に直す。**…** は強調、（週報）（12/8〜10）のような出どころは小さく薄く。"""
    t = html.escape(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    return re.sub(r"（((?:週報|日報|Xの投稿|[0-9]{1,2}/[0-9])[^（）]{0,16})）", r'<span class="src">（\1）</span>', t)


def fc_row(pt):
    """相場予想の1行。pt = [見出し, 文 または 文のリスト, 色の種類(buy/sell/wait/info。省略可)]"""
    body = pt[1] if isinstance(pt[1], list) else [pt[1]]
    tone = pt[2] if len(pt) > 2 and pt[2] in ("buy", "sell", "wait", "info") else "info"
    return '<div class="fcrow t-%s"><div class="fck">%s</div><ul>%s</ul></div>' % (tone, html.escape(pt[0]), "".join("<li>%s</li>" % rich(x) for x in body))


def build(cfg=None, datas=None, quotes=None):
    cfg = cfg or json.load(open(LEVELS, encoding="utf-8"))
    now = dt.datetime.now(JST)
    e = html.escape
    f = cfg["forecast"]
    parts = ['<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
             '<meta name="robots" content="noindex,nofollow"><title>相場予想とサイン（%s）</title><style>%s</style></head><body><div class="wrap">' % (e(cfg["issue"]), CSS)]
    parts.append('<h1>今月の相場予想と、いまのサイン</h1><p class="sub">東大ぱふぇっと氏の相場予測note %s（%s）をもとにした、購読者本人の学習用メモ。表示の更新：%s</p>' % (
        e(cfg["issue"]), e(cfg["as_of"]), now.strftime("%Y/%m/%d %H:%M")))
    parts.append('<section class="card"><h2>今月の相場予想（%s）</h2><p class="meta">%s時点の記述。記事は毎日書き足されるので、新しい更新があればそちらを優先する。</p>'
                 '<div class="quote">%s<small>%s</small></div>%s<div class="fc2">%s</div></section>' % (
                     e(cfg["issue"]), e(cfg["as_of"]), rich(f["headline"]), e(f["headline_note"]),
                     '<ul class="sum">%s</ul>' % "".join("<li>%s</li>" % rich(x) for x in f["summary"]) if f.get("summary") else "",
                     "".join(fc_row(pt) for pt in f["points"])))
    if datas is None:
        cfg, datas, quotes = gather(cfg)
    for a, data in zip(cfg["assets"], datas):
        parts.append(asset_html(a, data, now))
        for w in cfg.get("watch", []):      # 参考の欄。ウィジェットには出さない
            if w["after"] == a["key"]:
                parts.append(watch_html(w, load_watch(w)))
    if cfg.get("tickers"):
        parts.append(tickers_html(cfg, ticker_rows(cfg, datas, quotes or {})))
    if cfg.get("convert"):
        try:
            conv = load_conv(cfg)
            if conv:
                parts.append(conv_html(cfg, conv, datas[0]["price"]))
        except Exception as ex:      # 換算は補助の表。取れないときは表を出さず、ほかの表示は続ける
            print("convert skipped:", type(ex).__name__, file=sys.stderr)
    parts.append(rules_html(cfg, quotes or {}))
    parts.append('<p class="foot">このページは「いまの価格が、記事のどの水準のあたりにあるか」を示すだけで、売買を勧めるものではない。'
                 '水準と文言は %s のもの。月が替わったら levels.json を書き換える。転載・共有はしない。</p></div></body></html>' % e(cfg["issue"]))
    return "".join(parts)


def self_test():
    cfg = json.load(open(LEVELS, encoding="utf-8"))
    ok = True
    for a in cfg["assets"]:
        edges = sorted(set(x for z in a["zones"] for x in (z["min"], z["max"]) if x is not None))
        prev = None
        for v in edges:
            for p in (v - 1, v, v + 1):
                z = find_zone(a["zones"], p)
                print("%-6s %8s → %s" % (a["key"], fmt(p), z["name"] if z else "!! 該当なし"))
                ok = ok and z is not None
            below, at = find_zone(a["zones"], v - 1), find_zone(a["zones"], v)
            if below is at:
                print("!! 境界 %s で帯が変わらない" % v); ok = False
        for p in (1, 10 ** 6):
            ok = ok and find_zone(a["zones"], p) is not None
    for t in cfg.get("tickers", []):
        if "rules" not in t:
            continue
        for r in t["rules"]:
            v = r.get("max", r.get("min"))
            for p in (v - 0.01, v, v + 0.01):
                print("%-6s %10.2f → %s｜%s" % (t["name"], p, *[SIG[rule_sign(t, p)[0]][0], rule_sign(t, p)[1]]))
    for a in cfg["assets"]:
        for z in a["zones"]:
            ok = ok and all(k in z["sig"] for k in set(t["kind"] for t in cfg.get("tickers", []) if t.get("basis") == a["key"]))
    for etf, nq, lv, m, want in ((600.0, 25000.0, 25000.0, 3, 600.0), (600.0, 25000.0, 22500.0, 1, 540.0), (40.0, 25000.0, 22500.0, 3, 28.0), (40.0, 25000.0, 27500.0, 2, 48.0), (20.0, 25000.0, 22500.0, -3, 26.0)):
        got = conv_price(lv, etf, nq, m)
        print("換算 先物%s→%s 銘柄%s ×%d → %.2f（期待 %.2f）" % (fmt(nq), fmt(lv), etf, m, got, want)); ok = ok and abs(got - want) < 1e-9
    for w in cfg.get("watch", []):
        ok = ok and w["after"] in [a["key"] for a in cfg["assets"]]
        for v, _ in w["levels"]:
            got = [watch_side(p, v) for p in (v - 0.25, v, v + 0.25)]
            print("参考 %s の前後 → %s" % (fmt(v), " / ".join(got))); ok = ok and got == ["下", "ちょうど", "上"]
    steps = (cfg.get("rules") or {}).get("trail_steps", [])
    for i, x in enumerate(steps):
        got = (trail_stage(steps, x - 0.01), trail_stage(steps, x))
        print("高値から−%.2f%% → %d段階 / −%d%% → %d段階" % (x - 0.01, got[0], x, got[1]))
        ok = ok and got == (i, i + 1)
    print("TEST", "OK" if ok else "NG")
    return ok


if __name__ == "__main__":
    if "--test" in sys.argv:
        sys.exit(0 if self_test() else 1)
    if "--json" in sys.argv:
        try:
            print(json.dumps(status(), ensure_ascii=False))
        except Exception as ex:  # noqa
            print(json.dumps({"fatal": "%s: %s" % (type(ex).__name__, ex)}, ensure_ascii=False))
        sys.exit(0)
    page = build()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write(page)
    print("SAVED", OUT, len(page))
