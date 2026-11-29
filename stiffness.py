"""How much opening the device gives away under load at the hard stop.

Each load-bearing part is solved on its own by finite elements, held where it bears on its neighbours.
The pins and the clearances in the joints are added by hand.
Everything is in the device frame of design.py; the side view is the x-z plane.
"""

from dataclasses import dataclass

import numpy as np
from shapely.geometry import Point, box as rectangle

import parts
from assembly import about_lateral_axis
from design import DESIGN, Design
from fea import PETG_POISSON_RATIO, PETG_YOUNGS_MODULUS_MPA, Load, PartModel, PrintSettings, Support

TOOTH_FORCE_N = 50.0
GUIDE_PRINT_SETTINGS = PrintSettings(wall_mm=6 * 0.45, shell_mm=5 * 0.2, infill_density=0.4)
VOXEL_MM = 1.0  # within about 1 % of 0.75 mm voxels, at half the time
ON_SURFACE_MM = VOXEL_MM  # voxelised surfaces are stepped, so patches are found within a voxel of the true surface
CONTACT_PATCH_LENGTH_MM = 4.0
HAND_HALF_WIDTH_MM = 12.0
PLATES_PRINT_UP_AXIS = 1  # base and lever print on their sides
TRAYS_PRINT_UP_AXIS = 2


def _cross(a, b) -> float:
    return float(a[0] * b[1] - a[1] * b[0])


def _perpendicular(v) -> np.ndarray:
    """v turned 90 degrees counter-clockwise in the side view."""
    return np.array([-v[1], v[0]])


def _in_3d(v_xz) -> tuple[float, float, float]:
    return (float(v_xz[0]), 0.0, float(v_xz[1]))


def _xz(x: np.ndarray) -> np.ndarray:
    return np.array([x[0], x[2]])


def _on_hole(centre_xz, radius_mm: float, x: np.ndarray, normal: np.ndarray) -> np.ndarray:
    """Facets of a lateral hole's wall, which face its axis."""
    offset = (_xz(x).T - np.asarray(centre_xz)).T
    radius = np.hypot(*offset)
    return (np.abs(radius - radius_mm) < ON_SURFACE_MM) & (np.sum(_xz(normal) * offset, axis=0) < -0.3 * radius)


def _facing(normal: np.ndarray, direction_xz) -> np.ndarray:
    return _xz(normal).T @ np.asarray(direction_xz, float) > 0.5


def _within(x: np.ndarray, half_width_mm: float) -> np.ndarray:
    return np.abs(x[1]) < half_width_mm


@dataclass(frozen=True)
class FlexReport:
    opening_mm: float
    elastic_mm: dict[str, float]
    play_mm: dict[str, float]

    def lines(self) -> list[str]:
        lines = [f"Opening lost at the {self.opening_mm:.0f} mm stop with {TOOTH_FORCE_N:.0f} N between the teeth, printed as the guide says:"]
        lines += [f"  {name:28s} {mm:5.2f} mm" for name, mm in self.elastic_mm.items()]
        lines.append(f"  {'total flex':28s} {sum(self.elastic_mm.values()):5.2f} mm")
        lines.append("Plus play in the joints, at most:")
        lines += [f"  {name:28s} {mm:5.2f} mm" for name, mm in self.play_mm.items()]
        return lines


class LoadCase:
    """Positions and forces in the side view with the handles just on the hard stop and the hand squeezing them."""

    def __init__(self, d: Design):
        self.d = d
        self.opening_mm = d.max_opening_mm
        tilt = d.tray_tilt_rad(self.opening_mm)
        # the lower tray is free to pivot, so the teeth push square to it; the upper teeth take the same force back
        self.push_on_upper_teeth = np.array([np.sin(tilt), np.cos(tilt)])
        self.hinge = d.hinge_xz(self.opening_mm)
        self.pivot = d.pivot_xz
        along, up = d.base_handle_direction, d.base_handle_up
        self.stop = d.screw_axis_point_xz - (d.handle_gap_offset_mm + d.screw_boss_depth_mm) * up
        self.lever_grip = self.pivot + d.hand_from_pivot_mm * along - (d.pivot_to_lever_edge_mm + d.lever_handle_depth_mm) * up
        self.base_grip = self.pivot + d.hand_from_pivot_mm * along + (d.base_handle_depth_mm - d.handle_gap_offset_mm) * up

    @property
    def force_on_lever(self) -> np.ndarray:
        return TOOTH_FORCE_N * self.push_on_upper_teeth

    @property
    def force_on_upper_tray(self) -> np.ndarray:
        return -TOOTH_FORCE_N * self.push_on_upper_teeth

    def hand_force_on_lever(self) -> np.ndarray:
        up = self.d.base_handle_up
        force = -_cross(self.hinge - self.pivot, self.force_on_lever) / _cross(self.lever_grip - self.pivot, up) * up
        assert force @ up > 0, "the hand must push the lever handle towards the base handle"
        return force

    def hand_force_on_base(self, tooth_contact: np.ndarray) -> np.ndarray:
        up = self.d.base_handle_up
        force = -_cross(tooth_contact - self.pivot, self.force_on_upper_tray) / _cross(self.base_grip - self.pivot, up) * up
        assert force @ up < 0, "the hand must push the base handle towards the lever handle"
        return force

    def pivot_force_on_pin_from_lever(self) -> np.ndarray:
        return self.force_on_lever + self.hand_force_on_lever()

    def hinge_motion_from_pivot_shift(self, lever_pivot_shift: np.ndarray) -> float:
        """Opening lost when the lever's pivot moves relative to the base's while the handle stays on the stop."""
        along = self.d.base_handle_direction
        # the lever slides along the stop by s and turns about it by angle: pivot shift = s * along + angle * perp(pivot - stop)
        matrix = np.column_stack([along, _perpendicular(self.pivot - self.stop)])
        slide_mm, angle_rad = np.linalg.solve(matrix, lever_pivot_shift)
        hinge_shift = slide_mm * along + angle_rad * _perpendicular(self.hinge - self.stop)
        return float(hinge_shift @ self.push_on_upper_teeth)


def lever_flex_mm(case: LoadCase, settings: PrintSettings) -> float:
    d = case.d
    solid = about_lateral_axis(parts.plate_to_device(parts.lever(d, fine_details=False)), d.pivot_xz, d.lever_rotation_rad(case.opening_mm))
    model = PartModel(solid, PLATES_PRINT_UP_AXIS, settings, VOXEL_MM)
    up, along = d.base_handle_up, d.base_handle_direction
    n = case.push_on_upper_teeth

    def pivot_hole(x, normal):
        return _on_hole(case.pivot, d.pin_hole_diameter_mm / 2, x, normal)

    def under_stop(x, normal):
        offset = (_xz(x).T - case.stop).T
        return (np.abs(up @ offset) < ON_SURFACE_MM) & (np.abs(along @ offset) < 10.0) & _facing(normal, up)

    def hook_bearing(x, normal):
        offset = (_xz(x).T - case.hinge).T
        return _on_hole(case.hinge, d.hook_inner_radius_mm, x, normal) & (n @ offset > 0.3 * d.hook_inner_radius_mm)

    def under_fingers(x, normal):
        offset = (_xz(x).T - case.lever_grip).T
        return (np.abs(up @ offset) < ON_SURFACE_MM) & (np.abs(along @ offset) < HAND_HALF_WIDTH_MM) & _facing(normal, -up)

    loads = [Load(hook_bearing, _in_3d(case.force_on_lever)), Load(under_fingers, _in_3d(case.hand_force_on_lever()))]
    u = model.solve([Support(pivot_hole), Support(under_stop, _in_3d(up))], loads)
    return float(_xz(model.mean_displacement(u, hook_bearing)) @ n)


@dataclass(frozen=True)
class TangContacts:
    """Where the upper mouthpiece's tang bears in the socket, and the forces there."""

    front_x_mm: float  # tang bottom on the socket floor
    rear_x_mm: float  # tang top on the socket roof
    pin_xz: np.ndarray
    tooth_contact_xz: np.ndarray
    front_force_up_N: float
    rear_force_up_N: float
    pin_force_x_N: float


def _tang_patches(d: Design, half_width_mm: float, faces_tang: bool):
    """Where tang and socket meet: the tang's bottom at the front and top at the rear, and the pin hole.

    faces_tang selects the faces of the tang (true) or of the socket around it (false).
    """
    tang_start = d.head_front_x_mm + 0.3
    tang_end = d.head_front_x_mm + d.tang_length_mm
    outward = 1.0 if faces_tang else -1.0

    def front_bottom(x, normal):
        near = (np.abs(x[2] + d.tray_floor_mm) < ON_SURFACE_MM) & (x[0] > tang_start) & (x[0] < tang_start + CONTACT_PATCH_LENGTH_MM)
        return near & _within(x, half_width_mm) & (outward * normal[2] < -0.5)

    def rear_top(top_z_mm):
        def where(x, normal):
            near = (np.abs(x[2] - top_z_mm) < ON_SURFACE_MM) & (x[0] > tang_end - CONTACT_PATCH_LENGTH_MM) & (x[0] < tang_end)
            return near & _within(x, half_width_mm) & (outward * normal[2] > 0.5)

        return where

    def pin_hole(x, normal):
        return _on_hole(d.mouthpiece_pin_xz, d.pin_hole_diameter_mm / 2, x, normal)

    return front_bottom, rear_top, pin_hole


def upper_mouthpiece_flex_mm(case: LoadCase, settings: PrintSettings) -> tuple[float, TangContacts]:
    d = case.d
    model = PartModel(parts.upper_mouthpiece(d, fine_details=False), TRAYS_PRINT_UP_AXIS, settings, VOXEL_MM)
    half_tang = d.lever_thickness_mm / 2 - 0.1
    front_bottom, rear_top, pin_hole = _tang_patches(d, half_tang, faces_tang=True)
    tang_top = rear_top(d.tang_top_z_mm)

    def incisors(x, normal):
        return (np.abs(x[2]) < ON_SURFACE_MM) & (normal[2] > 0.5) & (x[0] > -d.channel_width_mm / 2) & (x[0] < d.channel_width_mm / 2)

    tooth = _xz(model.patch_centroid(incisors))
    front_x = model.patch_centroid(front_bottom)[0]
    rear_x = model.patch_centroid(tang_top)[0]
    pin = np.asarray(d.mouthpiece_pin_xz, float)
    load = case.force_on_upper_tray
    # forces on the tang: z at the front and rear contacts, x at the pin; moments about the pin
    matrix = np.array([[1.0, 1.0], [front_x - pin[0], rear_x - pin[0]]])
    front_up, rear_up = np.linalg.solve(matrix, [-load[1], -_cross(tooth - pin, load)])
    assert front_up > 0 > rear_up, "the tang must bear down on the socket floor at the front and up on the roof at the rear"
    contacts = TangContacts(front_x, rear_x, pin, tooth, front_up, rear_up, -load[0])

    supports = [Support(front_bottom, (0, 0, 1)), Support(tang_top, (0, 0, 1)), Support(pin_hole, (1, 0, 0)), Support(pin_hole, (0, 1, 0))]
    u = model.solve(supports, [Load(incisors, _in_3d(load))])
    return float(_xz(model.mean_displacement(u, incisors)) @ -case.push_on_upper_teeth), contacts


def base_flex_mm(case: LoadCase, contacts: TangContacts, settings: PrintSettings) -> float:
    """Opening lost to the base bending under the upper mouthpiece, which turns the tang in its socket."""
    d = case.d
    model = PartModel(parts.plate_to_device(parts.base(d, fine_details=False)), PLATES_PRINT_UP_AXIS, settings, VOXEL_MM)
    up, along = d.base_handle_up, d.base_handle_direction
    socket_floor, rear_top, pin_holes = _tang_patches(d, d.slot_width_mm / 2, faces_tang=False)
    socket_roof = rear_top(d.socket_top_z_mm)

    def pivot_holes(x, normal):
        return _on_hole(case.pivot, d.pin_hole_diameter_mm / 2, x, normal)

    def stop_face(x, normal):
        offset = (_xz(x).T - case.stop).T
        return (np.abs(up @ offset) < ON_SURFACE_MM) & (np.abs(along @ offset) < 10.0) & _facing(normal, -up)

    def under_palm(x, normal):
        offset = (_xz(x).T - case.base_grip).T
        return (np.abs(up @ offset) < ON_SURFACE_MM) & (np.abs(along @ offset) < HAND_HALF_WIDTH_MM) & _facing(normal, up)

    loads = [
        Load(socket_floor, (0, 0, -contacts.front_force_up_N)),
        Load(socket_roof, (0, 0, -contacts.rear_force_up_N)),
        Load(pin_holes, (-contacts.pin_force_x_N, 0, 0)),
        Load(under_palm, _in_3d(case.hand_force_on_base(contacts.tooth_contact_xz))),
    ]
    u = model.solve([Support(pivot_holes), Support(stop_face, _in_3d(up))], loads)
    front_z = model.mean_displacement(u, socket_floor)[2]
    rear_z = model.mean_displacement(u, socket_roof)[2]
    pin_x = model.mean_displacement(u, pin_holes)[0]
    angle_rad = (rear_z - front_z) / (contacts.rear_x_mm - contacts.front_x_mm)
    pin = contacts.pin_xz
    origin_shift = np.array([pin_x, front_z - angle_rad * (contacts.front_x_mm - pin[0])])
    tooth_shift = origin_shift + angle_rad * _perpendicular(contacts.tooth_contact_xz - pin)
    return float(tooth_shift @ -case.push_on_upper_teeth)


def pivot_pin_compliance_mm_per_N(d: Design) -> float:
    """Pin bending and shear between the base cheeks, loaded across the lever's width, flats square to the load."""
    radius = d.pivot_pin_diameter_mm / 2
    half_flat = radius * parts.SNAP_PIN_HALF_FLAT_FRACTION
    section = Point(0, 0).buffer(radius, quad_segs=64).intersection(rectangle(-radius, -half_flat, radius, half_flat))
    area_mm2 = section.area
    coords = np.asarray(section.exterior.coords)
    # second moment about the axis parallel to the flats, by the polygon formula
    xs, zs = coords[:, 0], coords[:, 1]
    crossings = xs[:-1] * zs[1:] - xs[1:] * zs[:-1]
    second_moment_mm4 = abs(np.sum((zs[:-1] ** 2 + zs[:-1] * zs[1:] + zs[1:] ** 2) * crossings) / 12)
    span_mm = d.slot_width_mm + d.base_cheek_mm
    loaded_mm = d.lever_thickness_mm
    shear_modulus = PETG_YOUNGS_MODULUS_MPA / (2 * (1 + PETG_POISSON_RATIO))
    bending = (8 * span_mm**3 - 4 * span_mm * loaded_mm**2 + loaded_mm**3) / (384 * PETG_YOUNGS_MODULUS_MPA * second_moment_mm4)
    shear = ((span_mm - loaded_mm) / 4 + loaded_mm / 8) / (0.9 * shear_modulus * area_mm2)
    return bending + shear


def flex_report(d: Design = DESIGN, settings: PrintSettings = GUIDE_PRINT_SETTINGS) -> FlexReport:
    case = LoadCase(d)
    upper_mm, contacts = upper_mouthpiece_flex_mm(case, settings)
    pin_force = case.pivot_force_on_pin_from_lever()
    pin_compliance = pivot_pin_compliance_mm_per_N(d)
    elastic = {
        "lever": lever_flex_mm(case, settings),
        "upper mouthpiece": upper_mm,
        "base, turning the socket": base_flex_mm(case, contacts, settings),
        "pivot pin bending": case.hinge_motion_from_pivot_shift(pin_compliance * pin_force),
    }
    pivot_clearance = d.pin_hole_clearance_mm * pin_force / np.linalg.norm(pin_force)
    socket_turn_rad = d.tang_to_socket_roof_gap_mm / (contacts.rear_x_mm - contacts.front_x_mm)
    front = np.array([contacts.front_x_mm, -d.tray_floor_mm])
    play = {
        "pivot pin in its holes": case.hinge_motion_from_pivot_shift(pivot_clearance),
        "tang in its socket": float(socket_turn_rad * _perpendicular(contacts.tooth_contact_xz - front) @ -case.push_on_upper_teeth),
    }
    return FlexReport(case.opening_mm, elastic, play)


if __name__ == "__main__":
    print("\n".join(flex_report().lines()))
