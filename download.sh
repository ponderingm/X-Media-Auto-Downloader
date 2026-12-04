#!/bin/bash

# cron 実行時にも /usr/local/bin (gallery-dl 等) を確実に参照する
export PATH="/usr/local/bin:$PATH"

# 設定ファイルパス
URL_LIST="/downloads/urls.txt"
COOKIE_FILE="/config/cookies.txt"
ARCHIVE_FILE="/config/archive.sqlite3"
PLUGIN_RUNNER="/app/plugin_runner.py"
STATUS_NOTIFIER="/app/notify_status.py"

# ログファイル設定
LOG_FILE="/config/download.log"

START_TS=$(date +%s)
PROCESSED_COUNT=0
ERROR_COUNT=0
ERROR_DETAILS=""

# ログ出力関数 (stdout とファイルの両方に出力)
log() {
    local msg="$1"
    echo "$(date '+%Y-%m-%d %H:%M:%S') $msg" | tee -a "$LOG_FILE"
}

record_error() {
    local msg="$1"
    ERROR_COUNT=$((ERROR_COUNT + 1))
    if [ -z "$ERROR_DETAILS" ]; then
        ERROR_DETAILS="$msg"
    else
        ERROR_DETAILS="${ERROR_DETAILS}\n${msg}"
    fi
}

notify_status() {
    local status="$1"
    local end_ts
    end_ts=$(date +%s)
    local duration=$((end_ts - START_TS))
    if [ -f "$STATUS_NOTIFIER" ]; then
        python3 "$STATUS_NOTIFIER" \
            --status "$status" \
            --processed "$PROCESSED_COUNT" \
            --errors "$ERROR_COUNT" \
            --duration "$duration" \
            --detail "$(printf '%b' "$ERROR_DETAILS")" \
            --config-dir "/config" || true
    fi
}

# URLからアカウント名を抽出する関数 (x.com / twitter.com に対応)
extract_account() {
    echo "$1" | sed -E 's#^https?://(www\.|mobile\.)?(x|twitter)\.com/@?([^/?#]+).*$#\3#'
}

if command -v gallery-dl >/dev/null 2>&1; then
    GALLERY_DL_CMD=(gallery-dl)
elif python3 -m gallery_dl --version >/dev/null 2>&1; then
    GALLERY_DL_CMD=(python3 -m gallery_dl)
else
    ERR_MSG="Error: gallery-dl is not available (checked: 'gallery-dl' and 'python3 -m gallery_dl'). Verify installation in the container, then rebuild/restart the container if needed."
    log "$ERR_MSG"
    record_error "$ERR_MSG"
    notify_status "error"
    exit 1
fi

log "----------------------------------------"
log "Job started"

# 初回用デフォルトファイル作成
if [ ! -f "$URL_LIST" ]; then
    echo "# Download Targets (1 URL per line)" > "$URL_LIST"
    echo "# Comment out with #" >> "$URL_LIST"
fi

if [ -f "$URL_LIST" ]; then
    # 行ごとに読み込み
    while IFS= read -r url || [ -n "$url" ]; do
        # 空行・コメント行スキップ
        [[ -z "$url" ]] && continue
        [[ "$url" =~ ^#.*$ ]] && continue

        # 整形
        url=$(echo "$url" | tr -d '\r' | xargs)
        log "Processing: $url"
        PROCESSED_COUNT=$((PROCESSED_COUNT + 1))

        # URLからアカウント名を抽出してアカウント別ディレクトリを決定
        account=$(extract_account "$url")
        if [ -n "$account" ] && [ "$account" != "$url" ]; then
            DOWNLOAD_DIR="/downloads/$account"
            mkdir -p "$DOWNLOAD_DIR"
        else
            log "Warning: Could not extract account name from URL, using /downloads/_unknown"
            DOWNLOAD_DIR="/downloads/_unknown"
            mkdir -p "$DOWNLOAD_DIR"
        fi

        # gallery-dl が cookies.txt を更新できない権限環境でも落ちないよう作業用コピーを使う
        WORK_COOKIE="/tmp/cookies_work.txt"
        if [ -f "$COOKIE_FILE" ]; then
            cp "$COOKIE_FILE" "$WORK_COOKIE"
            COOKIE_ARGS=(--cookies "$WORK_COOKIE")
        else
            COOKIE_ARGS=()
        fi

        # 実行 (履歴管理あり)
        "${GALLERY_DL_CMD[@]}" "${COOKIE_ARGS[@]}" \
                               --directory "$DOWNLOAD_DIR" \
                               --download-archive "$ARCHIVE_FILE" \
                               "$url" 2>&1 | tee -a "$LOG_FILE"
        GD_EXIT=${PIPESTATUS[0]}
        if [ "$GD_EXIT" -ne 0 ]; then
            record_error "gallery-dl failed (exit=$GD_EXIT) for $url"
        fi

        # プラグインディスパッチャ（投稿本文の特定文字列に反応するプラグインを独立実行）
        if [ -f "$PLUGIN_RUNNER" ]; then
            python3 "$PLUGIN_RUNNER" \
                --url "$url" \
                --account "$account" \
                --download-dir "$DOWNLOAD_DIR" \
                --downloads-root "/downloads" \
                --config-dir "/config" \
                --cookies "$WORK_COOKIE" 2>&1 | tee -a "$LOG_FILE"
            PR_EXIT=${PIPESTATUS[0]}
            if [ "$PR_EXIT" -ne 0 ]; then
                log "Warning: plugin_runner exited with status $PR_EXIT for $url"
                record_error "plugin_runner failed (exit=$PR_EXIT) for $url"
            fi
        fi

    done < "$URL_LIST"
else
    log "Error: $URL_LIST not found."
    record_error "$URL_LIST not found."
fi

log "Job finished"
log "----------------------------------------"

if [ "$ERROR_COUNT" -gt 0 ]; then
    notify_status "error"
else
    notify_status "ok"
fi
