# Build from a pinned, known working authenticated-front-door image.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
COPY ki2ci_auth.py ki2ci_signing.py ki2artifact_signing.py ki2sign_service.py ki2ci_stable.py ki2repository-public.json /app/
COPY ki2ci_theme.py ki2ci_theme.css ki2ci_theme.js kikios-kiki-wordmark-v1.png kikios-yellow-boot-v1.png /app/
COPY kiki-web-icon.png kiki-web-wordmark.png /app/
