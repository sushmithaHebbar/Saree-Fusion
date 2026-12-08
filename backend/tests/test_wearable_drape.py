"""Offline mannequin drape: each swatch lands on its own part of the saree."""

import os

import cv2
import numpy as np
import pytest

import wearable_drape

ASSETS = os.path.join(os.path.dirname(__file__), "..", "static", "assets")
RED, GREEN, BLUE = (40, 40, 200), (40, 180, 40), (200, 60, 40)   # BGR


@pytest.fixture(scope="module")
def render(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("drape")
    paths = []
    for name, colour in (("body", RED), ("pallu", BLUE), ("border", GREEN)):
        path = str(tmp / f"{name}.png")
        cv2.imwrite(path, np.full((200, 200, 3), colour, np.uint8))
        paths.append(path)
    out = str(tmp / "out.png")
    assert wearable_drape.render_wearable(*paths, out, ASSETS, ASSETS)
    return cv2.imread(out)


@pytest.mark.parametrize("x,y,channel", [
    (330, 170, 1),   # shoulder border
    (332, 500, 1),   # front border
    (255, 478, 1),   # diagonal pleat border
    (235, 940, 1),   # hem border
    (440, 850, 0),   # pallu
    (410, 500, 2),   # body
    (278, 335, 2),   # dark gap in the photo, covered with body fabric
])
def test_each_swatch_covers_its_part(render, x, y, channel):
    assert int(np.argmax(render[y, x])) == channel


def test_background_and_mannequin_are_untouched(render):
    base = cv2.imread(os.path.join(ASSETS, "mannequin_base.jpg"))
    for y, x in ((50, 50), (500, 100), (150, 260), (90, 297)):
        assert np.abs(render[y, x].astype(int) - base[y, x]).max() <= 2


def test_pleat_folds_survive(render):
    """The rendered pleats follow the light and shadow of the real ones."""
    base = cv2.imread(os.path.join(ASSETS, "mannequin_base.jpg"))
    hsv = cv2.cvtColor(base, cv2.COLOR_BGR2HSV)[760:870, 215:295]
    ground = (np.abs(hsv[:, :, 0].astype(int) - 95) < 10) & (hsv[:, :, 1] > 150)
    got = cv2.cvtColor(render, cv2.COLOR_BGR2GRAY)[760:870, 215:295][ground]
    assert np.corrcoef(got, hsv[:, :, 2][ground])[0, 1] > 0.8
