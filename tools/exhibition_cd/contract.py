"""Pure CD contracts. No Docker, network, filesystem writes or deployment."""

import re
from dataclasses import dataclass

RELEASE_SOURCE = "https://github.com/Trend-Leader-capstoneProject/feature"
RELEASE_IMAGE = "ghcr.io/trend-leader-capstoneproject/trend-leader-backend"


class Hold(ValueError):
    """A deployment precondition failed."""


@dataclass(frozen=True)
class Release:
    revision: str
    manifest_digest: str
    image_id: str

    def __post_init__(self):
        if not isinstance(self.revision, str) or not re.fullmatch(
            r"[0-9a-f]{40}", self.revision
        ):
            raise Hold("INVALID_REVISION")
        for value in (self.manifest_digest, self.image_id):
            if not isinstance(value, str) or not re.fullmatch(
                r"sha256:[0-9a-f]{64}", value
            ):
                raise Hold("INVALID_DIGEST")


    @property
    def config_digest(self):
        """The v1 release JSON image_id is the published config digest."""
        return self.image_id

    @property
    def image_ref(self):
        return RELEASE_IMAGE + "@" + self.manifest_digest


@dataclass(frozen=True)
class RuntimeIdentity:
    """Host-specific identity derived from a verified single-platform release."""

    release: Release
    store: str

    def __post_init__(self):
        if type(self.release) is not Release or self.store not in ("classic", "containerd"):
            raise Hold("UNSUPPORTED_IMAGE_STORE")

    @property
    def runtime_image_id(self):
        if self.store == "containerd":
            return self.release.manifest_digest
        return self.release.config_digest


def host_value_equal(key, a, b):
    """Preserve the v2 normalization of Docker's omitted OOM default."""
    if key == "OomKillDisable":
        a = False if a is None else a
        b = False if b is None else b
        return type(a) is bool and type(b) is bool and a is b
    return type(a) is type(b) and a == b


def trend_response_ok(body):
    """Minimal structural gate; not proof of data preservation or freshness."""
    if not isinstance(body, dict) or body.get("success") is not True:
        return False
    data = body.get("data")
    if not isinstance(data, dict):
        return False
    items = data.get("items")
    if not isinstance(items, list):
        return False
    ids = set()
    for item in items:
        if not isinstance(item, dict):
            return False
        trend_id = item.get("trend_id")
        if type(trend_id) is not int or trend_id <= 0 or trend_id in ids:
            return False
        ids.add(trend_id)
        if not isinstance(item.get("related_articles"), list):
            return False
    return True
