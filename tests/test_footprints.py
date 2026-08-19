import pygerber.aperture as ap_lib
import pytest

from earthground.footprints.generics import SinglePad
from earthground.footprints.header import PointOneInchHeader, TwoRowThroughHoleHeader
from earthground.footprints.manufacturer_specific.ti import DGS_VSSOP
from earthground.footprints.passives import PassivePackage, PassiveSmd
from earthground.footprints.qfn import PackageSize, Qfn
from earthground.footprints.soic import SOIC
from earthground.footprints.sot import SC70, SOT23, SOT23_6
from earthground.footprints.transistor_outline import TO252, TO263, TO277A
from earthground.footprints.tssop import TSSOP, Pitch, Width

FOOTPRINTS = [
    (SinglePad, {"aperture": ap_lib.ApertureRectangle(0.5, 0.5)}),
    (TwoRowThroughHoleHeader, {"count": 10}),
    (PointOneInchHeader, {"count": 10}),
    (PassiveSmd, {"package": PassivePackage.C0402}),
    (Qfn, {"pin_count": 24, "size": PackageSize.S4_0MMx4_0MM, "pitch": 0.5}),
    (
        TSSOP,
        {
            "count": 24,
            "width": Width.W4_4MM,
            "pitch": Pitch.P0_5MM,
            "pad_size": (1.1, 0.85),
        },
    ),
]


@pytest.mark.parametrize("class_and_args", FOOTPRINTS)
def test_function(class_and_args):
    footprint, kwargs = class_and_args
    fp = footprint(**kwargs)
    assert fp


@pytest.mark.parametrize(
    "footprint",
    [
        TSSOP(24, Width.W4_4MM, Pitch.P0_5MM, (1.1, 0.85)),
        SOIC(8, (1.5, 0.6)),
        Qfn(24, PackageSize.S4_0MMx4_0MM, 0.5),
        DGS_VSSOP(10),
        SOT23(),
        SOT23_6(),
        SC70(),
        TO252(),
        TO263(),
        TO277A(),
        TwoRowThroughHoleHeader(10),
        PointOneInchHeader(10),
    ],
)
def test_directional_native_footprints_have_pin1_marker(footprint):
    assert footprint.silk
