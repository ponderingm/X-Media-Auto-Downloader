FROM python:3.11-slim

# 必須パッケージ (ffmpeg, cron)
RUN apt-get update && \
    apt-get install -y ffmpeg cron && \
    rm -rf /var/lib/apt/lists/*

# gallery-dl (install latest to stay compatible with X/Twitter changes)
RUN pip install --no-cache-dir --upgrade gallery-dl

# スクリプト・プラグイン配置
WORKDIR /app
COPY download.sh /download.sh
COPY entrypoint.sh /entrypoint.sh
COPY crontab /etc/cron.d/downloader-cron
COPY plugin_runner.py /app/plugin_runner.py
COPY notify_status.py /app/notify_status.py
COPY plugins /app/plugins

# 権限設定 & Crontab登録
RUN chmod +x /download.sh && \
    chmod +x /entrypoint.sh && \
    chmod 0644 /etc/cron.d/downloader-cron && \
    crontab /etc/cron.d/downloader-cron

WORKDIR /downloads

# エントリーポイント実行
CMD ["/entrypoint.sh"]
