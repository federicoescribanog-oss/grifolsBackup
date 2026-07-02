FROM debian:bookworm-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends bash ca-certificates curl jq tar \
    && rm -rf /var/lib/apt/lists/* \
    && curl -L https://aka.ms/downloadazcopy-v10-linux -o /tmp/azcopy.tar.gz \
    && mkdir -p /tmp/azcopy \
    && tar -xzf /tmp/azcopy.tar.gz -C /tmp/azcopy --strip-components=1 \
    && install -m 0755 /tmp/azcopy/azcopy /usr/local/bin/azcopy \
    && rm -rf /tmp/azcopy /tmp/azcopy.tar.gz

WORKDIR /app
COPY scripts/run_onelake_azcopy_backup.sh /app/scripts/run_onelake_azcopy_backup.sh
COPY config/onelake-azcopy-config.sample.json /app/config/onelake-azcopy-config.sample.json
RUN mkdir -p /app/state /app/audit && chmod +x /app/scripts/run_onelake_azcopy_backup.sh

ENTRYPOINT ["/app/scripts/run_onelake_azcopy_backup.sh"]
CMD ["--config", "/app/config/onelake-azcopy-config.sample.json"]
