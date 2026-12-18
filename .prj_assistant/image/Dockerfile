FROM ghcr.io/pandazxx/codex-slack-agent-minimal:rc

USER root

ARG SOLIDCRAFT_VERSION=0.63.0
ARG MITCAD_VERSION=0.88.0

ENV DEBIAN_FRONTEND=noninteractive \
    LIBGL_ALWAYS_SOFTWARE=1 \
    MITCAD_NO_UPDATE_CHECK=1 \
    SOLIDCRAFT_CLI=/usr/local/bin/solidcraft-cli \
    SOLIDCRAFT_NO_DOWNLOAD=1

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl git \
        # Mitcad's AppImage bundles Qt 6 and OCCT but takes these from the system (ldd of 0.88.0)
        libgl1 libegl1 libglx0 libopengl0 libglib2.0-0 libwayland-client0 libwayland-cursor0 \
        libx11-xcb1 libxkbcommon0 libfontconfig1 libdbus-1-3 \
        # software GPU: Mesa llvmpipe (OpenGL) and lavapipe (Vulkan)
        libgl1-mesa-dri libvulkan1 mesa-vulkan-drivers \
        # Mitcad ships only the xcb and wayland Qt platform plugins, so it needs an X server
        xvfb \
    && rm -rf /var/lib/apt/lists/*

# SolidCraft CLI: one binary (needs only libc), checked against the release's SHA256SUMS.txt
RUN set -eux; cd /tmp; \
    base=https://github.com/tangency-labs/solidcraft/releases/download/v${SOLIDCRAFT_VERSION}; \
    tgz=solidcraft-cli-${SOLIDCRAFT_VERSION}-linux-x86_64.tar.gz; \
    curl -fsSLO "$base/$tgz"; curl -fsSLO "$base/SHA256SUMS.txt"; \
    grep " $tgz\$" SHA256SUMS.txt | sha256sum -c -; \
    tar -xzf "$tgz"; install -m755 solidcraft-cli-*/solidcraft-cli /usr/local/bin/solidcraft-cli; \
    rm -rf /tmp/solidcraft-cli-* /tmp/SHA256SUMS.txt

# Mitcad CLI: the AppImage is extracted (containers have no FUSE) and wrapped in xvfb-run
RUN set -eux; cd /tmp; \
    curl -fsSL -o mitcad.AppImage \
        https://github.com/mitcad/Mitcad/releases/download/v${MITCAD_VERSION}/Mitcad-${MITCAD_VERSION}-x86_64.AppImage; \
    chmod +x mitcad.AppImage; cd /opt; /tmp/mitcad.AppImage --appimage-extract >/dev/null; \
    mv squashfs-root mitcad; rm /tmp/mitcad.AppImage; \
    printf '#!/bin/sh\nexec xvfb-run -a /opt/mitcad/usr/bin/mitcad-cli "$@"\n' > /usr/local/bin/mitcad-cli; \
    chmod +x /usr/local/bin/mitcad-cli


USER appuser

# Gatekeeper (trimesh + manifold3d booleans), the SolidCraft Python wrapper and mr-deed itself
RUN pip install --no-cache-dir \
        "solidcraft==${SOLIDCRAFT_VERSION}" trimesh manifold3d numpy scipy rtree networkx
        
