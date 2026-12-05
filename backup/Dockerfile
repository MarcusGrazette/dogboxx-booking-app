# Image for the db-backup Railway cron service (.railway/railway.ts).
#
# Built from the official Postgres image so pg_dump is always the server's own
# major version — pg_dump refuses to dump a newer server. When Railway's
# Postgres moves to a new major version, bump this tag (and the postgres:<N>
# tag in .github/workflows/restore-db.yml).
FROM postgres:18-trixie

RUN apt-get update \
    && apt-get install -y --no-install-recommends awscli curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# awscli 2.23+ adds CRC checksums to every upload by default; Cloudflare
# recommends turning that off for R2.
ENV AWS_REQUEST_CHECKSUM_CALCULATION=when_required \
    AWS_RESPONSE_CHECKSUM_VALIDATION=when_required \
    AWS_DEFAULT_REGION=auto

COPY backup/backup.sh /usr/local/bin/backup.sh
RUN chmod +x /usr/local/bin/backup.sh

# Replace the postgres image's entrypoint (which would start a server).
ENTRYPOINT []
CMD ["/usr/local/bin/backup.sh"]
