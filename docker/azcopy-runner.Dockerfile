FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl tar \
    && rm -rf /var/lib/apt/lists/* \
    && curl -L https://aka.ms/downloadazcopy-v10-linux -o /tmp/azcopy.tar.gz \
    && mkdir -p /tmp/azcopy \
    && tar -xzf /tmp/azcopy.tar.gz -C /tmp/azcopy --strip-components=1 \
    && install -m 0755 /tmp/azcopy/azcopy /usr/local/bin/azcopy \
    && rm -rf /tmp/azcopy /tmp/azcopy.tar.gz

WORKDIR /app
COPY scripts/run_onelake_azcopy_backup.py /app/scripts/run_onelake_azcopy_backup.py
COPY config/onelake-azcopy-config.sample.json /app/config/onelake-azcopy-config.sample.json
RUN mkdir -p /app/state /app/audit && chmod +x /app/scripts/run_onelake_azcopy_backup.py

ENTRYPOINT ["python", "/app/scripts/run_onelake_azcopy_backup.py"]
CMD ["--config", "/app/config/onelake-azcopy-config.sample.json"]
