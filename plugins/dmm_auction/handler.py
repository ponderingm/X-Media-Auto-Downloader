"""DMM (FANZA) Auction plugin handler for X-Media-Auto-Downloader."""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent / "config.json"
AUCTION_URL_RE = re.compile(r"https?://(?:www\.)?dmm\.co\.jp/auction/-/detail/=/aid=(\d+)/?")
AUCTION_IMG_RE = re.compile(
    r"https://pics\.dmm\.co\.jp/adult-auction/[^\"'\s<>]+?\.(?:jpg|jpeg|png|webp)",
    re.I,
)
TITLE_RE = re.compile(r"<title>(.*?)</title>", re.S)


def load_config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def fetch_bytes(url: str, headers: dict, retries: int) -> tuple[bytes, str]:
    last_err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = resp.read()
                charset = resp.headers.get_content_charset() or "utf-8"
                return data, charset
        except Exception as exc:
            last_err = exc
            time.sleep(1.5 * (attempt + 1))
    raise last_err


def select_best_images(urls: list[str], ignored_re: re.Pattern, min_width: int) -> list[str]:
    main_codes = set()
    for u in urls:
        m_main = re.search(r"/adult-auction/\d+/([^/]+)/main/", u)
        if m_main:
            main_codes.add(m_main.group(1))

    by_key: dict[str, tuple[int, str]] = {}
    for u in set(urls):
        if ignored_re.search(u):
            continue
        if main_codes:
            m_code = re.search(r"/adult-auction/\d+/([^/]+)/", u)
            if not m_code or m_code.group(1) not in main_codes:
                continue
        m = re.match(r"(.+?)(?:_(\d+)x(\d+))?(\.[a-z]+)$", u, re.I)
        if not m:
            continue
        base, w_str, h_str, ext = m.groups()
        if w_str and h_str and int(w_str) < min_width:
            continue
        area = int(w_str) * int(h_str) if (w_str and h_str) else 9999999
        key = base + ext.lower()
        prev = by_key.get(key)
        if prev is None or area > prev[0]:
            by_key[key] = (area, u)
    return sorted(
        (v[1] for v in by_key.values()),
        key=lambda s: (0 if "/main/" in s else 1, s),
    )


def infer_category(title: str, category_keywords: dict[str, list[str]]) -> str:
    for category, keywords in category_keywords.items():
        if any(kw in title for kw in keywords):
            return category
    return "その他コスプレ"


def safe_dirname(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_")


def build_symlinks(items: list[dict], out_dir: Path) -> None:
    by_cat_dir = out_dir / "by_category"
    by_pose_dir = out_dir / "by_pose"
    for item in items:
        aid = item["aid"]
        cat = safe_dirname(item.get("costume_category", "その他コスプレ"))
        for img in item.get("images", []):
            src = Path(img["path"])
            if not src.exists():
                continue
            shot = img.get("shot_type", "other")
            pose = img.get("pose", "other")

            cat_dir = by_cat_dir / cat / shot
            cat_dir.mkdir(parents=True, exist_ok=True)
            cat_link = cat_dir / f"{aid}_{src.name}"
            if not cat_link.exists():
                os.symlink(os.path.relpath(src, cat_dir), cat_link)

            pose_dir = by_pose_dir / shot / pose
            pose_dir.mkdir(parents=True, exist_ok=True)
            pose_link = pose_dir / f"{aid}_{src.name}"
            if not pose_link.exists():
                os.symlink(os.path.relpath(src, pose_dir), pose_link)


def make_rel_path(abs_path: str, out_dir: Path) -> str:
    return os.path.relpath(Path(abs_path), out_dir)


def generate_markdown(items: list[dict], pose_labels: dict, shot_labels: dict) -> str:
    cat_counts = Counter(i.get("costume_category", "未分類") for i in items)
    shot_counts = Counter()
    pose_counts = Counter()
    for i in items:
        for img in i.get("images", []):
            shot_counts[img.get("shot_type", "other")] += 1
            pose_counts[img.get("pose", "other")] += 1

    lines = [
        "# 衣装オークション ポーズ・衣装資料集",
        "",
        f"- 収録オークション数: **{len(items)}件**",
        f"- 総画像数: **{sum(len(i.get('images', [])) for i in items)}枚**（着衣姿: {shot_counts['worn']}枚 / 衣装単体: {shot_counts['costume_only']}枚 / その他: {shot_counts['other']}枚）",
        "- ビジュアル一覧: `catalog.html`",
        "- フォルダ分類: `by_category/`（衣装カテゴリ別） / `by_pose/`（ポーズ別）",
        "",
        "## 衣装カテゴリ別集計",
        "| カテゴリ | 案件数 |",
        "|---|---:|",
    ]
    for cat, cnt in cat_counts.most_common():
        lines.append(f"| {cat} | {cnt} |")

    lines.extend(["", "## ポーズ別集計", "| ポーズ | コード | 枚数 |", "|---|---|---:|"])
    for pose, cnt in pose_counts.most_common():
        lines.append(f"| {pose_labels.get(pose, pose)} | `{pose}` | {cnt} |")

    by_cat: dict[str, list[dict]] = defaultdict(list)
    for item in items:
        by_cat[item.get("costume_category", "未分類")].append(item)

    lines.extend(["", "## カテゴリ別詳細一覧"])
    for cat, cnt in cat_counts.most_common():
        lines.extend(["", f"### {cat} ({cnt}件)"])
        for item in by_cat[cat]:
            aid = item["aid"]
            title = item.get("dmm_title") or f"aid={aid}"
            tags = ", ".join(item.get("costume_tags", []))
            summary = item.get("costume_summary", "")
            date_str = item["tweets"][0]["date"][:10] if item.get("tweets") else ""
            lines.append(f"- **[{aid}] {title}** ({date_str})")
            lines.append(f"  - 特徴: {summary} (`{tags}`)")
            lines.append(f"  - URL: {item['auction_url']}")
            for img in item.get("images", []):
                shot_jp = shot_labels.get(img.get("shot_type", "other"), "その他")
                pose_jp = pose_labels.get(img.get("pose", "other"), img.get("pose", ""))
                cap = img.get("caption", "")
                lines.append(f"  - [{shot_jp} / {pose_jp}] `{Path(img['path']).name}` — {cap}")
    return "\n".join(lines) + "\n"


def generate_html(items: list[dict], out_dir: Path, pose_labels: dict, shot_labels: dict) -> str:
    payload = [
        {
            "aid": item["aid"],
            "title": item.get("dmm_title", "") or f"aid={item['aid']}",
            "url": item.get("auction_url", ""),
            "date": item["tweets"][0]["date"][:10] if item.get("tweets") else "",
            "category": item.get("costume_category", "その他コスプレ"),
            "tags": item.get("costume_tags", []),
            "summary": item.get("costume_summary", ""),
            "images": [
                {
                    "rel": make_rel_path(img["path"], out_dir),
                    "abs": img["path"],
                    "source": img.get("source", "dmm"),
                    "shot_type": img.get("shot_type", "other"),
                    "pose": img.get("pose", "other"),
                    "has_banner": bool(img.get("has_banner", False)),
                    "caption": img.get("caption", ""),
                }
                for img in item.get("images", [])
            ],
        }
        for item in items
    ]
    data_json = json.dumps(payload, ensure_ascii=False)
    pose_json = json.dumps(pose_labels, ensure_ascii=False)
    shot_json = json.dumps(shot_labels, ensure_ascii=False)

    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>衣装オークション 資料集</title>
<style>
  :root {{ --bg:#121318; --card:#1c1e26; --border:#2e3240; --text:#eef0f6; --muted:#9aa0b4; --accent:#f472b6; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:system-ui,sans-serif; background:var(--bg); color:var(--text); }}
  header {{ padding:16px 24px; background:var(--card); border-bottom:1px solid var(--border); position:sticky; top:0; z-index:20; }}
  h1 {{ margin:0 0 10px; font-size:1.2rem; }}
  .controls {{ display:flex; flex-wrap:wrap; gap:10px; align-items:center; }}
  select, input, button {{ background:#121318; color:var(--text); border:1px solid var(--border); padding:7px 12px; border-radius:8px; font-size:.9rem; }}
  button.active {{ background:var(--accent); color:#111; border-color:var(--accent); font-weight:600; }}
  .stats {{ margin-left:auto; color:var(--muted); font-size:.85rem; }}
  main {{ padding:20px 24px; max-width:1600px; margin:0 auto; }}
  .auction-card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:16px; margin-bottom:18px; }}
  .auction-head {{ display:flex; flex-wrap:wrap; gap:10px; align-items:baseline; margin-bottom:8px; }}
  .auction-title {{ font-weight:700; font-size:1.05rem; }}
  .badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:.75rem; background:#2a2d3d; color:var(--accent); }}
  .summary {{ color:var(--muted); font-size:.88rem; margin-bottom:12px; }}
  .img-grid, .flat-grid {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(220px, 1fr)); gap:12px; }}
  .img-box {{ background:#14161d; border:1px solid var(--border); border-radius:8px; overflow:hidden; cursor:pointer; display:flex; flex-direction:column; }}
  .img-box img {{ width:100%; height:240px; object-fit:contain; background:#0b0c10; }}
  .img-meta {{ padding:8px; font-size:.78rem; color:var(--muted); }}
  .img-meta strong {{ color:var(--text); display:block; margin-bottom:3px; }}
  dialog#lightbox {{ background:#0b0c10; color:var(--text); border:1px solid var(--border); border-radius:12px; max-width:92vw; max-height:92vh; padding:16px; }}
  dialog#lightbox::backdrop {{ background:rgba(0,0,0,.82); }}
  dialog#lightbox img {{ max-width:86vw; max-height:74vh; display:block; margin:0 auto 10px; }}
</style>
</head>
<body>
<header>
  <h1>衣装オークション ポーズ・衣装資料集</h1>
  <div class="controls">
    <button id="mode-grouped" class="active">案件別</button>
    <button id="mode-flat">画像一覧</button>
    <select id="filter-cat"><option value="">全衣装カテゴリ</option></select>
    <select id="filter-shot">
      <option value="">着衣・単体すべて</option>
      <option value="worn">着衣姿のみ</option>
      <option value="costume_only">衣装単体のみ</option>
    </select>
    <select id="filter-pose"><option value="">全ポーズ</option></select>
    <label style="font-size:.85rem;color:var(--muted);display:flex;align-items:center;gap:4px;">
      <input type="checkbox" id="hide-banner"> バナー付きを隠す
    </label>
    <input type="search" id="search-box" placeholder="キーワード検索" style="min-width:220px;">
    <span class="stats" id="stats"></span>
  </div>
</header>
<main id="container"></main>
<dialog id="lightbox">
  <img id="lb-img" src="" alt="">
  <div id="lb-info" style="font-size:.9rem;margin-bottom:8px;"></div>
  <button onclick="document.getElementById('lightbox').close()">閉じる</button>
</dialog>
<script>
const DATA = {data_json};
const POSE_LABELS = {pose_json};
const SHOT_LABELS = {shot_json};
let viewMode = 'grouped';
const catSel = document.getElementById('filter-cat');
const shotSel = document.getElementById('filter-shot');
const poseSel = document.getElementById('filter-pose');
const hideBanner = document.getElementById('hide-banner');
const searchBox = document.getElementById('search-box');
const container = document.getElementById('container');
const statsEl = document.getElementById('stats');
[...new Set(DATA.map(d => d.category))].sort().forEach(c => {{
  const opt = document.createElement('option'); opt.value = c; opt.textContent = c; catSel.appendChild(opt);
}});
Object.entries(POSE_LABELS).forEach(([k, v]) => {{
  const opt = document.createElement('option'); opt.value = k; opt.textContent = v; poseSel.appendChild(opt);
}});
function openLightbox(img, item) {{
  document.getElementById('lb-img').src = img.rel;
  document.getElementById('lb-info').innerHTML = `<strong>${{item.title}}</strong> (${{item.date}})<br>[${{SHOT_LABELS[img.shot_type] || img.shot_type}} / ${{POSE_LABELS[img.pose] || img.pose}}] ${{img.caption}}`;
  document.getElementById('lightbox').showModal();
}}
function render() {{
  const cat = catSel.value, shot = shotSel.value, pose = poseSel.value, noBanner = hideBanner.checked, q = searchBox.value.trim().toLowerCase();
  const filtered = []; let totalImgs = 0;
  for (const item of DATA) {{
    if (cat && item.category !== cat) continue;
    const blob = (item.title + ' ' + item.summary + ' ' + item.tags.join(' ')).toLowerCase();
    const imgs = item.images.filter(im => (!shot || im.shot_type === shot) && (!pose || im.pose === pose) && (!noBanner || !im.has_banner) && (!q || blob.includes(q) || im.caption.toLowerCase().includes(q)));
    if (imgs.length) {{ filtered.push({{ item, imgs }}); totalImgs += imgs.length; }}
  }}
  statsEl.textContent = `${{filtered.length}} 案件 / ${{totalImgs}} 枚`;
  container.innerHTML = '';
  if (viewMode === 'grouped') {{
    for (const {{ item, imgs }} of filtered) {{
      const card = document.createElement('div'); card.className = 'auction-card';
      card.innerHTML = `<div class="auction-head"><span class="auction-title">${{item.title}}</span><span class="badge">${{item.category}}</span><span style="color:var(--muted);font-size:.82rem;">${{item.date}} | aid=${{item.aid}}</span></div><div class="summary">${{item.summary}}</div>`;
      const grid = document.createElement('div'); grid.className = 'img-grid';
      for (const im of imgs) {{
        const box = document.createElement('div'); box.className = 'img-box';
        box.innerHTML = `<img loading="lazy" src="${{im.rel}}" alt=""><div class="img-meta"><strong>${{SHOT_LABELS[im.shot_type] || im.shot_type}} / ${{POSE_LABELS[im.pose] || im.pose}}</strong>${{im.caption}}</div>`;
        box.onclick = () => openLightbox(im, item); grid.appendChild(box);
      }}
      card.appendChild(grid); container.appendChild(card);
    }}
  }} else {{
    const grid = document.createElement('div'); grid.className = 'flat-grid';
    for (const {{ item, imgs }} of filtered) {{
      for (const im of imgs) {{
        const box = document.createElement('div'); box.className = 'img-box';
        box.innerHTML = `<img loading="lazy" src="${{im.rel}}" alt=""><div class="img-meta"><strong>${{POSE_LABELS[im.pose] || im.pose}} (${{item.category}})</strong>${{im.caption}}</div>`;
        box.onclick = () => openLightbox(im, item); grid.appendChild(box);
      }}
    }}
    container.appendChild(grid);
  }}
}}
document.getElementById('mode-grouped').onclick = e => {{ viewMode='grouped'; e.target.classList.add('active'); document.getElementById('mode-flat').classList.remove('active'); render(); }};
document.getElementById('mode-flat').onclick = e => {{ viewMode='flat'; e.target.classList.add('active'); document.getElementById('mode-grouped').classList.remove('active'); render(); }};
[catSel, shotSel, poseSel, hideBanner].forEach(el => el.onchange = render);
searchBox.oninput = render; render();
</script>
</body>
</html>
"""


def resolve_discord_webhook(config_dir: Path, cfg: dict) -> str:
    env_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if env_url:
        return env_url
    secret_path = config_dir / "plugins" / cfg.get("discord_secret_filename", "dmm_auction_secret.json")
    if secret_path.exists():
        try:
            data = json.loads(secret_path.read_text(encoding="utf-8"))
            return str(data.get("discord_webhook_url", "")).strip()
        except Exception as exc:
            print(f"[dmm_auction] Failed to read {secret_path}: {exc}", file=sys.stderr)
    return ""


def build_discord_embeds(entries: list[dict], cfg: dict) -> list[dict]:
    embeds = []
    color = int(cfg.get("discord_embed_color", 16020150))
    for entry in entries:
        imgs = entry.get("images", [])
        worn_cnt = sum(1 for im in imgs if im.get("shot_type") == "worn")
        costume_cnt = sum(1 for im in imgs if im.get("shot_type") == "costume_only")
        date_str = entry["tweets"][0]["date"][:10] if entry.get("tweets") else ""
        preview_url = next(
            (im.get("url", "") for im in imgs if im.get("source") == "dmm" and im.get("url")),
            "",
        )
        embed: dict = {
            "title": f"[{entry.get('costume_category', '衣装')}] {entry.get('dmm_title') or entry['aid']}",
            "url": entry.get("auction_url", ""),
            "color": color,
            "fields": [
                {"name": "出品ID", "value": str(entry["aid"]), "inline": True},
                {"name": "投稿日", "value": date_str or "-", "inline": True},
                {"name": "収集枚数", "value": f"着衣 {worn_cnt}枚 / 単体 {costume_cnt}枚", "inline": True},
            ],
        }
        if preview_url:
            embed["image"] = {"url": preview_url}
        embeds.append(embed)
    return embeds


def send_discord_notifications(webhook_url: str, entries: list[dict], cfg: dict) -> None:
    if not webhook_url or not entries:
        return
    chunk_size = int(cfg.get("discord_max_embeds_per_post", 10))
    embeds = build_discord_embeds(entries, cfg)
    headers = {
        "Content-Type": "application/json",
        "User-Agent": cfg["user_agent"],
    }
    for i in range(0, len(embeds), chunk_size):
        payload = {
            "username": cfg.get("discord_username", "DMM Auction Watcher"),
            "content": f"新着衣装オークションを {len(entries)} 件カタログへ追加しました。" if i == 0 else "",
            "embeds": embeds[i : i + chunk_size],
        }
        req = urllib.request.Request(
            webhook_url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                if resp.status >= 400:
                    print(f"[dmm_auction] Discord webhook returned HTTP {resp.status}", file=sys.stderr)
        except Exception as exc:
            print(f"[dmm_auction] Failed to send Discord notification: {exc}", file=sys.stderr)


def main() -> int:
    payload = json.loads(sys.stdin.read())
    cfg = load_config()

    downloads_root = Path(payload["downloads_root"])
    out_dir = downloads_root / payload.get("output_subdir", "tanpopo_auction_catalog")
    out_dir.mkdir(parents=True, exist_ok=True)
    catalog_json_path = out_dir / "catalog.json"

    catalog: list[dict] = (
        json.loads(catalog_json_path.read_text(encoding="utf-8"))
        if catalog_json_path.exists()
        else []
    )
    existing_aids = {str(item["aid"]) for item in catalog}

    by_aid: dict[str, dict] = {}
    for tw in payload.get("tweets", []):
        m = AUCTION_URL_RE.search(tw.get("content", ""))
        if not m:
            continue
        aid = m.group(1)
        if aid in existing_aids:
            continue
        entry = by_aid.setdefault(
            aid,
            {
                "aid": aid,
                "auction_url": f"https://www.dmm.co.jp/auction/-/detail/=/aid={aid}/",
                "tweets": [],
            },
        )
        entry["tweets"].append(
            {
                "tweet_id": tw["tweet_id"],
                "date": tw.get("date", ""),
                "content": tw.get("content", ""),
            }
        )

    if not by_aid:
        print("[dmm_auction] No new auction AIDs in matched posts.")
        return 0

    download_dir = Path(payload["download_dir"])
    x_files_by_tid: dict[str, list[Path]] = {}
    if download_dir.exists():
        for p in sorted(download_dir.glob("*.*")):
            x_files_by_tid.setdefault(p.name.split("_")[0], []).append(p)

    headers = {"User-Agent": cfg["user_agent"], "Cookie": "age_check_done=1;"}
    ignored_re = re.compile(cfg["ignored_thumb_pattern"], re.I)
    new_entries = []

    for aid, info in by_aid.items():
        dmm_title = ""
        dmm_images_meta = []
        try:
            raw, charset = fetch_bytes(info["auction_url"], headers, cfg["max_retries"])
            html_doc = raw.decode(charset, errors="replace")
            tm = TITLE_RE.search(html_doc)
            if tm:
                dmm_title = re.sub(r"\s+", " ", tm.group(1)).strip()
            best_imgs = select_best_images(
                AUCTION_IMG_RE.findall(html_doc), ignored_re, cfg["min_image_width"]
            )
            aid_dir = out_dir / "images" / "dmm" / aid
            if best_imgs:
                aid_dir.mkdir(parents=True, exist_ok=True)
            for idx, img_url in enumerate(best_imgs):
                fname = img_url.split("/")[-1].split("?")[0]
                dest = aid_dir / fname
                if not dest.exists() or dest.stat().st_size == 0:
                    img_bytes, _ = fetch_bytes(img_url, headers, cfg["max_retries"])
                    dest.write_bytes(img_bytes)
                    time.sleep(0.2)
                is_main = "/main/" in img_url
                is_last_sub = (not is_main) and (idx == len(best_imgs) - 1) and len(best_imgs) >= 2
                dmm_images_meta.append(
                    {
                        "path": str(dest),
                        "url": img_url,
                        "source": "dmm",
                        "shot_type": "costume_only" if is_last_sub else "worn",
                        "pose": "flat_lay" if is_last_sub else ("front_bust" if is_main else "front_full"),
                        "has_banner": is_main,
                        "caption": "衣装単体（自動分類）" if is_last_sub else "着衣姿（自動分類）",
                    }
                )
        except Exception as exc:
            print(f"[dmm_auction] Error fetching aid={aid}: {exc}", file=sys.stderr)

        x_images_meta = []
        for tw in info["tweets"]:
            for xp in x_files_by_tid.get(str(tw["tweet_id"]), []):
                x_images_meta.append(
                    {
                        "path": str(xp),
                        "source": "x",
                        "shot_type": "worn",
                        "pose": "front_bust",
                        "has_banner": True,
                        "caption": "X告知画像（自動分類）",
                    }
                )

        new_entries.append(
            {
                "aid": aid,
                "auction_url": info["auction_url"],
                "dmm_title": dmm_title,
                "tweets": info["tweets"],
                "costume_category": infer_category(dmm_title, cfg["category_keywords"]),
                "costume_tags": ["プラグイン自動収集"],
                "costume_summary": dmm_title or "自動収集されたオークション",
                "images": dmm_images_meta + x_images_meta,
            }
        )
        time.sleep(cfg["request_sleep_sec"])

    updated = new_entries + catalog
    catalog_json_path.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
    build_symlinks(new_entries, out_dir)
    (out_dir / "catalog.md").write_text(
        generate_markdown(updated, cfg["pose_labels"], cfg["shot_labels"]),
        encoding="utf-8",
    )
    (out_dir / "catalog.html").write_text(
        generate_html(updated, out_dir, cfg["pose_labels"], cfg["shot_labels"]),
        encoding="utf-8",
    )
    webhook_url = resolve_discord_webhook(Path(payload["config_dir"]), cfg)
    send_discord_notifications(webhook_url, new_entries, cfg)
    print(f"[dmm_auction] Added {len(new_entries)} auction(s). Total: {len(updated)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
