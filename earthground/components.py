from typing import TYPE_CHECKING, Dict, List, Optional, Set

import earthground.footprint_types as ft
from earthground.pins import (
    AnalogPinRatings,
    AnalogPinSpec,
    BasePinRatings,
    BasePinSpec,
    ConnectionPolicy,
    DifferentialInterfaceSpec,
    DifferentialPolarity,
    DigitalMode,
    DigitalPinRatings,
    DigitalPinSpec,
    DriveStyle,
    ErcCharacteristics,
    InternalDigitalFeatures,
    NoConnectPinSpec,
    PassivePinSpec,
    Pin,
    PinContainer,
    PinDirection,
    PinInterfaceRef,
    PinSpec,
    PowerPinSpec,
    PowerRole,
    RelativeThreshold,
    SignalDomain,
    UnspecifiedPinSpec,
    UnusedPolicy,
    pin_sort_key,
)
from earthground.ratings import Ratings
from earthground.sourcing import EvidenceMode, Lifecycle
import earthground.standard_values as sv

if TYPE_CHECKING:
    import earthground.schematic as sch


def validate_net_name(
    value: object,
    *,
    owner: str,
    argument: str = "net_name",
) -> str:
    """Return a valid net name or raise before it can enter design state."""
    if not isinstance(value, str):
        raise TypeError(
            f"{owner} argument '{argument}' must be a str, got {type(value).__name__}"
        )
    if not value:
        raise ValueError(f"{owner} argument '{argument}' cannot be empty")
    return value


def validate_net_names(owner: str, **names: object) -> None:
    for argument, value in names.items():
        validate_net_name(value, owner=owner, argument=argument)


_RATINGS_ATTRIBUTES = ("abs_max", "recommended")


def require_component_ratings(
    component: "Component", attribute: str, value: object
) -> Ratings:
    """Return a component rating collection or raise a contextual type error."""
    if isinstance(value, Ratings):
        return value
    refdes_index = getattr(component, "refdes_index", None)
    identity = (
        component.refdes if refdes_index is not None else type(component).__name__
    )
    raise TypeError(
        f"{identity} ({type(component).__name__}): {attribute} must be an "
        "earthground.ratings.Ratings, "
        f"got {type(value).__name__}. Build it with Ratings(...), for example "
        'Ratings(vgs=sv.volts(min=-20, max=20, source="datasheet")).'
    )


class Net:
    def __init__(self, name: str = "UNASSIGNED") -> None:
        """
         Net represents an electrical connection between pins in a circuit

        :param name: The name of the net. Defaults to "UNASSIGNED".
        :type name: str, optional
        """

        self._name = ""
        self.name = name
        self.connections: Set["Pin"] = set()

    @property
    def name(self) -> str:
        return self._name

    @name.setter
    def name(self, value: str) -> None:
        self._name = validate_net_name(value, owner="Net()", argument="name")

    def __repr__(self) -> str:
        return f"Net<{self.name}>"

    def __str__(self) -> str:
        return f"Net<{self.name}>"


class Component:
    REFDES_MAP = {}
    abs_max = Ratings()
    recommended = Ratings()
    strap_pins = ()
    requires = ()
    thermal = None
    power = None

    def __setattr__(self, name, value):
        if name in _RATINGS_ATTRIBUTES:
            require_component_ratings(self, name, value)
        super().__setattr__(name, value)

    def __init__(self, refdes_prefix="U"):
        """
        Component base class with an optional reference designator prefix.

        :param refdes_prefix: The prefix for the refdes, defaults to "U".
        :type refdes_prefix: str, optional
        """

        self.refdes_index = None
        self.refdes_prefix = refdes_prefix
        self.refdes_postfix = ""
        self.name = ""
        self.mpn = ""
        self.manufacturer = ""
        self.description = ""
        self.datasheet = ""
        self.datasheet_revision = ""
        self.datasheet_sha256 = ""
        self._lead_time: Optional[sv.ValueBounds] = None
        self._lifecycle = Lifecycle.UNKNOWN
        self._procurement_mode = EvidenceMode.DIRECT
        self._documentation_mode = EvidenceMode.DIRECT
        self.alternates: list[str] = []
        self.distributor_ids: dict[str, str] = {}
        self.type = self.__class__.__name__
        self.parameters = {}
        self.pins = PinContainer()
        self.interfaces: Dict[str, DifferentialInterfaceSpec] = {}
        self.parent: Optional["Component"] = None
        self.footprint: ft.BaseFootprint = None
        self.virtual = False
        self.dnp = False  # DNP = Do Not Populate
        self.strap_pins = tuple(type(self).strap_pins)
        self.requires = tuple(type(self).requires)
        self.thermal = type(self).thermal
        self.power = type(self).power
        self._placed = False
        if self.refdes_prefix not in Component.REFDES_MAP:
            Component.REFDES_MAP[self.refdes_prefix] = 0
        Component.REFDES_MAP[self.refdes_prefix] += 1
        self.refdes_index = Component.REFDES_MAP[self.refdes_prefix]
        self.validate_ratings()

    def validate_ratings(self) -> None:
        """Validate instance- or class-declared component rating collections."""
        for attribute in _RATINGS_ATTRIBUTES:
            require_component_ratings(self, attribute, getattr(self, attribute))

    @property
    def lead_time(self) -> Optional[sv.ValueBounds]:
        return self._lead_time

    @lead_time.setter
    def lead_time(self, value) -> None:
        if value is None:
            self._lead_time = None
            return
        if isinstance(value, sv.ValueBounds):
            sv.require_bounds(value, "week", "lead_time")
            self._lead_time = value
            return
        raise TypeError("lead_time must be ValueBounds in weeks")

    @property
    def lifecycle(self) -> Lifecycle:
        return self._lifecycle

    @lifecycle.setter
    def lifecycle(self, value: Lifecycle) -> None:
        if not isinstance(value, Lifecycle):
            raise TypeError("lifecycle must be a Lifecycle value")
        self._lifecycle = value

    @property
    def procurement_mode(self) -> EvidenceMode:
        return self._procurement_mode

    @procurement_mode.setter
    def procurement_mode(self, value: EvidenceMode) -> None:
        if not isinstance(value, EvidenceMode):
            raise TypeError("procurement_mode must be an EvidenceMode value")
        self._procurement_mode = value

    @property
    def documentation_mode(self) -> EvidenceMode:
        return self._documentation_mode

    @documentation_mode.setter
    def documentation_mode(self, value: EvidenceMode) -> None:
        if not isinstance(value, EvidenceMode):
            raise TypeError("documentation_mode must be an EvidenceMode value")
        self._documentation_mode = value

    def __str__(self):
        return f"{self.name}<{self.refdes}>"

    def __repr__(self):
        return f"{self.name}<{self.refdes}>"

    @property
    def refdes(self):
        """
        Generates the full reference designator for the component.

        :return: The full reference designator as a string.
        :rtype: str
        """

        postfix = self.refdes_postfix
        if postfix and not postfix.startswith("_"):
            postfix = "_" + postfix
        return f"{self.refdes_prefix}{self.refdes_index}{postfix}"

    @property
    def is_in_design(self):
        return self._placed

    def place(self, parent: "sch.Design"):
        self.parent = parent
        self._placed = True

    def pad(self, number: str | int):
        """Return a live pad anchor for placement and canned copper."""
        from earthground.geometry import PadReference

        return PadReference(self, str(number))

    def set_pins(self, nets: List[str] | Dict[str, str | Pin]) -> "Component":
        """
        Sets the pins for the component based on a list of net names or a dictionary mapping pin names to net names.

        :param nets: A list of net names or a dictionary mapping pin names to net names.
        :type nets: List[str] or Dict[str, str | Pin]
        :return: The component with the pins set.
        :rtype: Component
        """
        if not self._placed:
            raise ValueError("Component must be placed before setting pin nets!")
        if isinstance(nets, dict):
            items = ((self.pins.by_name(name), value) for name, value in nets.items())
        elif isinstance(nets, list):
            items = (
                (self.pins.by_index(index), value)
                for index, value in enumerate(nets, start=1)
            )
        else:
            raise ValueError("Invalid type for nets")

        connections = [(pin, value) for pin, value in items if value is not None]
        validate_net_names(
            "set_pins()",
            **{
                f"net_name_{index}": value
                for index, (_, value) in enumerate(connections)
                if not isinstance(value, Pin)
            },
        )
        for pin, connection in connections:
            if isinstance(connection, Pin):
                self.parent.connect([pin, connection])
            else:
                self.parent.join_net(pin, connection)
        return self

    def print(self):
        pad = max([len(p.name) for p in self.pins]) + 2
        print(f"{self.refdes} ({self.name})")
        print("." + "-" * pad + ".")
        for pin in sorted(self.pins, key=pin_sort_key):
            connection = "<NO CONNECTION>"
            if pin in self.parent.pin_to_net:
                connection = self.parent.pin_to_net[pin].name
            print(f"|{pin.name.rjust(pad)}|-- {connection}")
        print("'" + "-" * pad + "'\n")


class ModuleComponent(Component):
    def __init__(self, refdes_prefix="U"):
        super().__init__(refdes_prefix)


class Resistor(Component):
    def __init__(
        self,
        value,
        *,
        tolerance: Optional[sv.ValueBounds] = None,
        power_rating: Optional[sv.ValueBounds] = None,
        package_size: Optional[str] = None,
    ):
        """
        Resistor with a specified value and optional parameters.

        :param value: The resistance value of the resistor.
        :type value: str or :class:`sv.SiNumber`
        :param parameters: Additional parameters for the resistor.
        :type parameters: dict, optional
        """
        super().__init__()
        self.procurement_mode = EvidenceMode.RESOLVER
        self.documentation_mode = EvidenceMode.RESOLVER
        self.value = value
        if not isinstance(value, sv.SiNumber):
            self.value = sv.SiNumber(value, "Ω")
        self.name = f"RES_{self.value}"
        self.description = self.name
        self.pins = PinContainer.from_count(2, self, spec_class=PassivePinSpec)
        self.refdes_prefix = "R"
        sv.require_bounds(tolerance, "", "tolerance", allow_none=True)
        sv.require_bounds(power_rating, "W", "power_rating", allow_none=True)
        self.tolerance = tolerance
        self.power_rating = power_rating
        self.package_size = package_size
        self.parameters = {
            key: parameter
            for key, parameter in {
                "tolerance": tolerance,
                "power_rating": power_rating,
                "package_size": package_size,
            }.items()
            if parameter is not None
        }


class Capacitor(Component):
    def __init__(
        self,
        value,
        voltage,
        *,
        tolerance: Optional[sv.ValueBounds] = None,
        dielectric: Optional[str] = None,
        package_size: Optional[str] = None,
    ):
        """
        Capacitor with a specified value, voltage, and optional parameters.

        :param value: The capacitance value of the capacitor.
        :type value: str or :class:`sv.SiNumber`
        :param voltage: The voltage rating of the capacitor.
        :type voltage: str or :class:`sv.SiNumber`
        :param parameters: Additional parameters for the capacitor.
        :type parameters: dict, optional
        """
        super().__init__()
        self.procurement_mode = EvidenceMode.RESOLVER
        self.documentation_mode = EvidenceMode.RESOLVER
        self.value = sv.SiNumber(value, "F")
        self.voltage = sv.SiNumber(voltage, "V")
        self.name = f"CAP_{self.value}_{self.voltage}"
        self.description = self.name
        self.pins = PinContainer.from_count(2, self, spec_class=PassivePinSpec)
        self.refdes_prefix = "C"
        sv.require_bounds(tolerance, "", "tolerance", allow_none=True)
        if dielectric is not None and not isinstance(dielectric, str):
            raise TypeError("dielectric must be a string")
        self.tolerance = tolerance
        self.dielectric = dielectric
        self.package_size = package_size


class Inductor(Component):
    def __init__(
        self,
        value,
        *,
        current: Optional[sv.ValueBounds] = None,
        dcr: Optional[sv.ValueBounds] = None,
        tolerance: Optional[sv.ValueBounds] = None,
        package_size: Optional[str] = None,
    ):
        """
        Inductor with a specified value and optional parameters.

        :param value: The inductance value of the inductor.
        :type value: str or :class:`sv.SiNumber`
        :param kwargs: Additional parameters (e.g. current, dcr, package_size).
        :type kwargs: dict, optional
        """
        super().__init__(refdes_prefix="L")
        self.procurement_mode = EvidenceMode.RESOLVER
        self.documentation_mode = EvidenceMode.RESOLVER
        if not isinstance(value, sv.SiNumber):
            self.value = sv.SiNumber(value, "H")
        else:
            self.value = value
        self.name = f"IND_{self.value}"
        self.description = self.name
        self.pins = PinContainer.from_count(2, self, spec_class=PassivePinSpec)
        sv.require_bounds(current, "A", "current", allow_none=True)
        sv.require_bounds(dcr, "Ω", "dcr", allow_none=True)
        sv.require_bounds(tolerance, "", "tolerance", allow_none=True)
        self.current = current
        self.dcr = dcr
        self.tolerance = tolerance
        self.package_size = package_size


PASSIVE_TYPES = (Resistor, Capacitor, Inductor)
