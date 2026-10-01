from decimal import Decimal

import pytest

import earthground.components as cmp
from earthground.library.integrated_circuits.logic.level_shifters.lsf0102 import (
    LSF0102,
    LSF0102PartNumbers,
)
from earthground.ratings import Ratings
import earthground.standard_values as sv
from earthground.schematic import Design


def test_ratings_are_open_dimension_checked_and_immutable():
    ratings = Ratings(vin=sv.volts(1, max=5), custom_limit=sv.ohms(max=10))

    assert ratings["vin"].units == "V"
    assert ratings["custom_limit"].units == "Ω"
    with pytest.raises(TypeError):
        ratings["vin"] = sv.volts(max=6)
    with pytest.raises(ValueError, match="snake-case"):
        Ratings({"Supply Voltage": sv.volts(max=5)})
    with pytest.raises(ValueError, match="must use V"):
        Ratings(vin=sv.amps(max=1))


def test_component_defaults_and_lsf0102_reference_migration():
    assert not cmp.Component().abs_max
    part = LSF0102(LSF0102PartNumbers.LSF0102DCTR)

    assert isinstance(part.abs_max, Ratings)
    assert isinstance(part.recommended, Ratings)
    assert part.abs_max["i_channel"].max == Decimal("0.128")
    assert part.recommended["ta"] == sv.celsius(-40, max=125)
    assert isinstance(part.pins.by_name("A1").spec, cmp.DigitalPinSpec)
    assert part.pins.by_name("A1").erc.directions == frozenset(
        (cmp.PinDirection.BIDIRECTIONAL,)
    )
    assert part.pins.by_name("EN").erc.directions == frozenset(
        (cmp.PinDirection.INPUT,)
    )
    assert isinstance(part.pins.by_name("VREF_A").spec, cmp.PowerPinSpec)
    assert part.pins.by_name("VREF_A").erc.power_role is cmp.PowerRole.INPUT


@pytest.mark.parametrize("attribute", ["abs_max", "recommended"])
def test_component_rejects_invalid_ratings_assignment(attribute):
    part = cmp.Component(refdes_prefix="Q")

    with pytest.raises(
        TypeError,
        match=rf"{part.refdes} \(Component\): {attribute} must be an "
        r"earthground\.ratings\.Ratings, got object",
    ):
        setattr(part, attribute, object())


@pytest.mark.parametrize("attribute", ["abs_max", "recommended"])
def test_component_rejects_invalid_class_level_ratings_during_construction(attribute):
    bad_ratings = type("BadRatings", (cmp.Component,), {attribute: object()})

    with pytest.raises(
        TypeError,
        match=rf"Q\d+ \(BadRatings\): {attribute} must be an "
        r"earthground\.ratings\.Ratings, got object",
    ):
        bad_ratings(refdes_prefix="Q")


@pytest.mark.parametrize(
    "consumer",
    [
        lambda design: design.check_electrical(),
        lambda design: design.electrical_coverage(),
        lambda design: design.validate(skip_footprint_check=True),
        lambda design: design.thermal_report(),
    ],
)
@pytest.mark.parametrize("attribute", ["abs_max", "recommended"])
def test_ratings_consumers_reject_corrupted_component_state(consumer, attribute):
    design = Design("Bad ratings")
    part = design.add_component(cmp.Component(refdes_prefix="Q"))
    # Simulate state loaded or mutated without going through Component.__setattr__.
    object.__setattr__(part, attribute, object())

    with pytest.raises(
        TypeError,
        match=rf"{part.refdes} \(Component\): {attribute} must be an "
        r"earthground\.ratings\.Ratings, got object",
    ):
        consumer(design)
