# Garage with a shell, because the official image has none and start.sh needs one.
FROM dxflrs/garage:v2.6.0 AS garage

FROM alpine:3.24
COPY --from=garage /garage /usr/local/bin/garage
COPY garage.toml /etc/garage.toml
COPY start.sh ready.sh /usr/local/bin/
RUN chmod +x /usr/local/bin/*.sh && adduser -D service \
    && mkdir -p /var/lib/garage && chown service /var/lib/garage
USER service

CMD ["start.sh"]
