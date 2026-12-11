#!/usr/bin/env bash
# Verify that every digest-pinned image reference read from stdin resolves to
# a linux/amd64 image, the only platform in the titania cluster.
#
# Catches pins that the registry serves but the nodes cannot run, such as the
# empty image index Renovate pinned for docker:29.10.2-dind on 2026-12-11
# while Docker Hub was still publishing the tag (containerd: "no match for
# platform in manifest").
#
# Usage: grep -ohE '<ref regex>' files... | check-image-platforms.sh
set -euo pipefail

want_os=linux
want_arch=amd64
rc=0
checked=0

while read -r ref; do
  [[ -z "$ref" ]] && continue
  checked=$((checked + 1))
  if ! raw=$(docker buildx imagetools inspect --raw "$ref" 2>&1); then
    echo "::error::$ref: cannot fetch manifest: $raw"
    rc=1
    continue
  fi
  case "$(jq -r '.mediaType // empty' <<<"$raw")" in
    application/vnd.oci.image.index.v1+json | application/vnd.docker.distribution.manifest.list.v2+json)
      if jq -e --arg os "$want_os" --arg arch "$want_arch" \
        'any(.manifests[]?; .platform.os == $os and .platform.architecture == $arch)' <<<"$raw" >/dev/null; then
        echo "ok   $ref"
      else
        plats=$(jq -r '[.manifests[]?.platform | select(. != null) | "\(.os)/\(.architecture)"] | unique | join(", ")' <<<"$raw")
        echo "::error::$ref: image index has no $want_os/$want_arch manifest (platforms: ${plats:-none})"
        rc=1
      fi
      ;;
    *)
      # Single-platform manifest: read the platform from its image config.
      plat=$(docker buildx imagetools inspect "$ref" --format '{{json .Image}}' | jq -r '"\(.os)/\(.architecture)"')
      if [[ "$plat" == "$want_os/$want_arch" ]]; then
        echo "ok   $ref"
      else
        echo "::error::$ref: single-platform image is $plat, not $want_os/$want_arch"
        rc=1
      fi
      ;;
  esac
done

echo "checked $checked digest-pinned image reference(s)"
exit $rc
