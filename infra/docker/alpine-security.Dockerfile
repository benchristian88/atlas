# Patch libraries from the signed Alpine repositories used by each upstream image.
FROM nginx:1.30.8-alpine@sha256:8eb04fe3b385090e9aa02961f77398ad09b6bf33ab07f6669a5bb7acce22c0d3 AS gateway
RUN apk add --no-cache --upgrade 'libexpat=2.11.0-r0' 'libxml2=2.13.9-r5' 'zlib=1.4-r0'

FROM postgres:17.12-alpine@sha256:f9cf3e1f0066f0eb0c48707d864f0ac5941e9ff454a072077d97a4d278d07d73 AS postgres
RUN apk add --no-cache --upgrade 'libcrypto3=3.5.10-r0' 'libssl3=3.5.10-r0' 'libxml2=2.13.9-r5'

FROM redis:7.4.12-alpine@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe AS redis
RUN apk add --no-cache --upgrade 'libcrypto3=3.5.10-r0' 'libssl3=3.5.10-r0' 'zlib=1.4-r0'
