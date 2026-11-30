"""3D parts of the jaw stretcher, each in the frame it is designed in.

Plate parts (base, lever) are built in their print orientation: the side
profile lies in XY (x = device x, y = device z) and is extruded along Z.
`plate_to_device` turns them into the device frame (x forward, y lateral, z up).
Mouthpieces are built directly in device-like frames.
"""

from dataclasses import dataclass

import numpy as np
from manifold3d import CrossSection, Manifold
from scipy.interpolate import PchipInterpolator
from shapely.geometry import LineString, Polygon, box as rectangle

import geom
from design import DESIGN, Design, direction, offset_point


def plate_to_device(solid: Manifold) -> Manifold:
    return solid.rotate((90, 0, 0))


def extrude_side(profile_xz, lateral_min: float, lateral_max: float) -> Manifold:
    """Extrude a side profile (x, z) along the lateral axis, in the device frame."""
    return plate_to_device(geom.extrude(profile_xz, -lateral_max, -lateral_min))


def lateral_cylinder(centre_xz, radius: float, lateral_min: float, lateral_max: float) -> Manifold:
    return plate_to_device(geom.cylinder_z(centre_xz, radius, -lateral_max, -lateral_min))


# --------------------------------------------------------------------- plates
def base(d: Design = DESIGN, fine_details: bool = True) -> Manifold:
    """fine_details adds edge chamfers; they carry no load, so the stiffness analysis leaves them out."""
    half_width = d.base_width_mm / 2
    half_slot = d.slot_width_mm / 2
    if fine_details:
        solid = geom.extrude_chamfered(d.base_profile, -half_width, half_width, chamfer=1.0)
    else:
        solid = geom.extrude(d.base_profile, -half_width, half_width)
    grip = geom.rounded_edges_cutter(d.base_grip_edge, -half_width, half_width, d.grip_edge_radius_mm)

    pivot_pocket = geom.extrude(d.pivot_pocket_shape, -half_slot, half_slot)
    socket = geom.extrude(
        rectangle(d.head_front_x_mm - 1, -d.tray_floor_mm, d.head_front_x_mm + d.tang_length_mm + 0.4, d.socket_top_z_mm),
        -half_slot,
        half_slot,
    )
    hole_radius = d.pin_hole_diameter_mm / 2
    holes = [
        geom.cylinder_z(d.pivot_xz, hole_radius, -half_width, half_width),
        geom.cylinder_z(d.mouthpiece_pin_xz, hole_radius, -half_width, half_width),
    ]
    return solid - geom.union([grip, pivot_pocket, socket, *holes, _screw_hole(d), _nut_pocket(d)])


def _handle_frame(d: Design):
    """Origin on the screw axis at the pivot line; unit vectors along the handle and up."""
    return d.screw_axis_point_xz, d.base_handle_direction, d.base_handle_up


def nut_centre_offset_mm(d: Design) -> float:
    """Perpendicular position of the nut centre relative to the pivot line of the base handle."""
    return 3.0


def _screw_hole(d: Design) -> Manifold:
    origin, _, up = _handle_frame(d)
    radius = d.thread_major_diameter_mm / 2 + 0.45
    hole = Manifold.cylinder(60, radius, radius, geom.CIRCLE_SEGMENTS).translate((0, 0, -30))
    angle_deg = np.degrees(np.arctan2(up[1], up[0]))
    # cylinder along Z -> along X -> along `up` in the profile plane
    return hole.rotate((0, 90, 0)).rotate((0, 0, angle_deg)).translate((origin[0], origin[1], 0))


def _nut_pocket(d: Design) -> Manifold:
    origin, along, up = _handle_frame(d)
    half_length = d.nut_size_mm / 2 + 0.25
    half_height = d.nut_thickness_mm / 2 + 0.2
    centre = np.asarray(offset_point(origin, up, nut_centre_offset_mm(d)))
    corners = [centre + sx * half_length * along + sy * half_height * up for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    floor = 2.1
    return geom.extrude(Polygon(corners), -d.base_width_mm / 2 + floor, d.base_width_mm / 2 + 1)


def lever(d: Design = DESIGN, fine_details: bool = True) -> Manifold:
    """fine_details adds edge chamfers and the engraved scale; they carry no load, so the stiffness analysis leaves them out."""
    half = d.lever_thickness_mm / 2
    hole = geom.cylinder_z(d.pivot_xz, d.pin_hole_diameter_mm / 2, -half, half)
    grip = geom.rounded_edges_cutter(d.lever_grip_edge, -half, half, d.grip_edge_radius_mm)
    if not fine_details:
        return geom.extrude(d.lever_profile, -half, half) - geom.union([hole, grip])
    solid = geom.extrude_chamfered(d.lever_profile, -half, half, chamfer=0.8)
    engraving = geom.extrude(d.scale_engraving, half - 0.6, half + 1)
    return solid - geom.union([hole, grip, engraving])


# ----------------------------------------------------------------------- trays
@dataclass(frozen=True)
class TrayPlan:
    """Plan shapes shared by both trays, front teeth at the origin and the mouth towards -x."""

    inside_arch: Polygon  # everything the line through the tooth centres encloses
    tooth_channel: Polygon  # the floor the teeth rest on, between the rims
    inner_rim: Polygon  # tongue side
    outer_rim: Polygon  # lip side

    @property
    def outline(self):
        return geom.union_2d([self.tooth_channel, self.inner_rim, self.outer_rim])


def tray_plan(d: Design = DESIGN) -> TrayPlan:
    depth_points, half_widths = np.array(d.arch).T
    # interpolating against sqrt(depth) keeps the front of the arch blunt and smooth
    half_width = PchipInterpolator(np.sqrt(depth_points), half_widths)
    roots = np.linspace(0, np.sqrt(d.tray_depth_mm + 4.0), 60)
    right = [(-root**2, float(half_width(root))) for root in roots]
    left = [(x, -y) for x, y in right[:0:-1]]
    centreline = LineString(left + right)

    def clipped_at_rear(shape):
        return shape.intersection(rectangle(-d.tray_depth_mm, -60, 60, 60))

    inside_arch = clipped_at_rear(Polygon(centreline.coords))
    channel = clipped_at_rear(centreline.buffer(d.channel_width_mm / 2))
    rims = clipped_at_rear(centreline.buffer(d.channel_width_mm / 2 + d.rim_width_mm)).difference(channel)
    return TrayPlan(inside_arch, channel, inner_rim=rims.intersection(inside_arch), outer_rim=rims.difference(inside_arch))


def tooth_pad_shape(d: Design = DESIGN) -> Polygon:
    """Plan shape of the pad; it fits either tray, either way up."""
    return tray_plan(d).tooth_channel.buffer(-d.pad_to_rim_gap_mm)


def tooth_pads(d: Design = DESIGN) -> Manifold:
    """A pad for each tray, side by side: printed soft, or printed hard as templates for cutting sheet."""
    pad = geom.extrude(tooth_pad_shape(d), 0, d.pad_thickness_mm)
    _, y_min, _, _, y_max, _ = pad.bounding_box()
    return pad + pad.translate((0, y_max - y_min + 4, 0))


BACK_EDGE_BREAK_MM = 0.6  # on the tray floors' back face, the one away from the teeth


def _plate(shape, z_back: float, z_tooth_side: float) -> Manifold:
    """Tray floor with its back edge (the face away from the teeth) broken."""
    step = BACK_EDGE_BREAK_MM if z_tooth_side > z_back else -BACK_EDGE_BREAK_MM
    full = geom.extrude(shape, min(z_back + step, z_tooth_side), max(z_back + step, z_tooth_side))
    edge = geom.extrude(shape.buffer(-BACK_EDGE_BREAK_MM), min(z_back, z_back + step), max(z_back, z_back + step))
    return full + edge


def tray_rims(d: Design = DESIGN, fine_details: bool = True, slice_mm: float = 0.1) -> Manifold:
    """Both rims standing on z = 0 with rounded top edges. Each leans over the channel to hold a pad down by its edges.

    The lips grow at 45 degrees from underneath, so they print without support with the rims pointing up.
    """
    plan = tray_plan(d)
    if not fine_details:
        return geom.extrude(geom.union_2d([plan.inner_rim, plan.outer_rim]), 0, d.rim_height_mm)
    edge_starts_mm = d.rim_height_mm - d.rim_edge_radius_mm
    slices = [geom.extrude(_rim_section(plan, 0.0, 0.0), 0, d.pad_lip_underside_height_mm)]
    for z_bottom in np.arange(d.pad_lip_underside_height_mm, d.rim_height_mm - slice_mm / 2, slice_mm):
        z = z_bottom + slice_mm / 2
        lip_mm = min(z - d.pad_lip_underside_height_mm, d.pad_lip_overhang_mm)
        edge_inset_mm = d.rim_edge_radius_mm - np.sqrt(d.rim_edge_radius_mm**2 - max(z - edge_starts_mm, 0.0) ** 2)
        slices.append(geom.extrude(_rim_section(plan, lip_mm, edge_inset_mm), z_bottom, z_bottom + slice_mm))
    return geom.union(slices)


def _rim_section(plan: TrayPlan, lip_mm: float, edge_inset_mm: float):
    bare_rims = geom.union_2d([plan.inner_rim, plan.outer_rim])
    lips = bare_rims.buffer(lip_mm).intersection(plan.tooth_channel)
    rims = geom.rounded(geom.union_2d([bare_rims, lips]), convex_radius=0.5)
    return rims.buffer(-edge_inset_mm)


def upper_mouthpiece(d: Design = DESIGN, fine_details: bool = True) -> Manifold:
    """Upper tray, stem and tang in the device frame; prints as modelled (flat face down).

    fine_details adds the pad lips and softened edges; they carry no load, so the stiffness analysis leaves them out.
    """
    plan = tray_plan(d)
    tray_shape = geom.rounded(plan.outline.convex_hull, convex_radius=2.0)
    front_x = d.channel_width_mm / 2 + d.rim_width_mm - 2.0
    tang_start = d.head_front_x_mm + 0.3
    tang_end = d.head_front_x_mm + d.tang_length_mm
    tang_top = d.tang_top_z_mm
    stem_top = 5.6
    half_stem, half_tang = 12.0, d.lever_thickness_mm / 2 - 0.1
    stem_root_end_x = tang_start - 6.5  # the stem narrows from here to the tang
    stem_root = rectangle(front_x, -half_stem, stem_root_end_x, half_stem)
    # gussets fill out from the stem to the edge of the tray, flush with the rim tops, so the tray does not hinge where it meets the stem
    plate_shape = geom.union_2d([tray_shape, stem_root]).convex_hull
    plate = _plate(plate_shape, -d.tray_floor_mm, 0)
    gusset_plan = plate_shape.difference(tray_shape).buffer(d.rim_width_mm / 2).intersection(plate_shape)  # overlapping the outer rim
    gusset_edge_top = d.rim_height_mm - BACK_EDGE_BREAK_MM  # the outer top edge is broken like the plate's back edge
    gussets = geom.extrude(gusset_plan, 0, gusset_edge_top) + geom.extrude(gusset_plan.intersection(plate_shape.buffer(-BACK_EDGE_BREAK_MM)), gusset_edge_top, d.rim_height_mm)
    rims = tray_rims(d, fine_details)

    stem_profile = Polygon(
        [(front_x, -d.tray_floor_mm), (front_x, d.rim_height_mm), (front_x + 4, stem_top), (tang_start - 6, stem_top), (tang_start, tang_top), (tang_start + 1, tang_top), (tang_start + 1, -d.tray_floor_mm)]
    )
    stem_plan = Polygon(
        [(front_x, -half_stem), (stem_root_end_x, -half_stem), (tang_start - 1.0, -half_tang), (tang_start + 1, -half_tang), (tang_start + 1, half_tang), (tang_start - 1.0, half_tang), (stem_root_end_x, half_stem), (front_x, half_stem)]
    )
    if fine_details:
        stem = _soft_edged(geom.rounded(stem_profile, convex_radius=1.0), geom.rounded(stem_plan, convex_radius=1.5), half_stem, softness=1.2)
    else:
        stem = extrude_side(stem_profile, -half_stem, half_stem) ^ geom.extrude(stem_plan, -50, 50)

    tang_profile = geom.rounded(rectangle(tang_start, -d.tray_floor_mm, tang_end, tang_top), convex_radius=0.8)
    tang = extrude_side(tang_profile, -half_tang, half_tang)
    pin_hole = lateral_cylinder(d.mouthpiece_pin_xz, d.pin_hole_diameter_mm / 2, -half_tang - 1, half_tang + 1)
    return geom.union([plate, gussets, rims, stem, tang]) - pin_hole


def _soft_edged(profile_xz, plan_xy, half_width: float, softness: float, layer: float = 0.3) -> Manifold:
    """Intersection of a side extrusion and a plan extrusion with chamfered meeting edges."""
    steps = int(round(softness / layer))
    pieces = []
    for i in range(steps + 1):
        inset = i * layer
        side = extrude_side(profile_xz.buffer(-inset), -half_width, half_width)
        plan = geom.extrude(plan_xy.buffer(-(softness - inset)), -50, 50)
        pieces.append(side ^ plan)
    return geom.union(pieces)


def lower_tray(d: Design = DESIGN, fine_details: bool = True) -> Manifold:
    """Lower tray in its own frame: origin at the lower incisal edge, tooth plane z = 0, teeth below.

    fine_details adds the pad lips and rounded rim edges; they carry no load, so the stiffness analysis leaves them out.
    """
    plan = tray_plan(d)
    web = plan.inside_arch.intersection(rectangle(-60, -60, -6.0, 60))
    plate_shape = geom.rounded(geom.union_2d([plan.outline, web]), convex_radius=1.5)
    rims = tray_rims(d, fine_details).mirror((0, 0, 1))

    hinge_x, hinge_z = d.hinge_in_tray_xz
    half_slot = d.slot_width_mm / 2
    anchor_width = 3.4
    hinge_block_profile = geom.rounded(rectangle(hinge_x - 4.5, hinge_z - d.hinge_bar_radius_mm - 0.7, hinge_x + 4.5, d.tray_floor_mm), convex_radius=0.6)
    hinge_block = extrude_side(hinge_block_profile, -half_slot - anchor_width, half_slot + anchor_width)
    bar = lateral_cylinder((hinge_x, hinge_z), d.hinge_bar_radius_mm, -half_slot - 1, half_slot + 1)

    # open to the rear so the tray can swing right over the lever tip when it is hooked on
    reach = d.hook_inner_radius_mm + d.hook_lip_mm + 0.6
    slot = rectangle(-60, -half_slot, hinge_x + reach, half_slot)
    break_z = d.tray_floor_mm - BACK_EDGE_BREAK_MM
    outside_back_face = rectangle(-100, -100, 100, 100).difference(plate_shape.buffer(-BACK_EDGE_BREAK_MM))
    cut = geom.extrude(slot, -50, break_z) + geom.extrude(geom.union_2d([slot.buffer(BACK_EDGE_BREAK_MM), outside_back_face]), break_z, 50)
    # One cut through the plate and the hinge block leaves the bar across the slot and the anchors holding its ends, so each face
    # of the slot is a single face: faces of separate solids meeting in one plane leave slivers that slicers report as mesh errors.
    plate_and_hinge = geom.extrude(plate_shape, 0, d.tray_floor_mm) + hinge_block - (cut - bar)
    return geom.union([plate_and_hinge, rims])


# -------------------------------------------------------------------- hardware
SNAP_PIN_HALF_FLAT_FRACTION = 0.82  # the flats let the pin print lying down


def snap_pin(grip_length_mm: float, d: Design = DESIGN) -> Manifold:
    """Pivot pin, modelled lying down as printed: axis along X, flats top and bottom."""
    radius = d.pivot_pin_diameter_mm / 2
    head_thickness, barb_length, barb_overhang = 2.0, 6.5, 0.55
    half_flat = radius * SNAP_PIN_HALF_FLAT_FRACTION
    # half-profile (axial x, radial r), revolved about the axis
    x0 = grip_length_mm + 0.5
    profile = [
        (-head_thickness, 0),
        (-head_thickness, radius + 2.0),
        (0, radius + 2.0),
        (0, radius),
        (x0, radius),
        (x0, radius + barb_overhang),
        (x0 + barb_length, radius - 1.3),
        (x0 + barb_length, 0),
    ]
    # revolve wants (r, axial) and makes the axis Z
    body = CrossSection([np.array([(r, x) for x, r in profile])]).revolve(geom.CIRCLE_SEGMENTS).rotate((0, 90, 0))
    flats = geom.box((-10, 200), (-20, 20), (-half_flat, half_flat))
    slot_start = x0 - 11.0
    slot = geom.box((slot_start, x0 + barb_length + 1), (-0.9, 0.9), (-20, 20))
    relief = geom.cylinder_z((slot_start, 0), 1.3, -20, 20)
    return (body ^ flats) - slot - relief


def _thread(radius_major: float, length: float, d: Design) -> Manifold:
    """Single-start thread with 45-degree-ish flanks, as a twisted extrusion."""
    angles = np.linspace(0, 2 * np.pi, 180, endpoint=False)
    saw = np.abs(angles / np.pi - 1)  # 1 at angle 0, 0 at pi
    crest_flat, root_flat = 0.12, 0.12
    radial = np.clip((saw - root_flat) / (1 - root_flat - crest_flat), 0, 1)
    radii = radius_major - d.thread_depth_mm + d.thread_depth_mm * radial
    section = CrossSection([np.column_stack([radii * np.cos(angles), radii * np.sin(angles)])])
    turns = length / d.thread_pitch_mm
    # a right-handed helix turns counter-clockwise, seen from above, as it rises
    twist_deg = -360 * turns if d.thread_is_left_handed else 360 * turns
    return section.extrude(length, int(length / 0.2), twist_deg)


SCREW_KNOB_HEIGHT_MM, SCREW_THREAD_LENGTH_MM, SCREW_TIP_LENGTH_MM = 9.0, 47.0, 3.0
SCREW_TIP_END_RADIUS_MM = 3.0


def limit_screw(d: Design = DESIGN) -> Manifold:
    """Thumbscrew, modelled as printed: knob on the bed, thread pointing up."""
    knob_height, thread_length, tip_length = SCREW_KNOB_HEIGHT_MM, SCREW_THREAD_LENGTH_MM, SCREW_TIP_LENGTH_MM
    major = d.thread_major_diameter_mm / 2
    lobes = geom.union_2d([geom.circle((14.2 * np.cos(a), 14.2 * np.sin(a)), 3.0) for a in np.linspace(0, 2 * np.pi, 10, endpoint=False)])
    knob_shape = geom.rounded(geom.circle((0, 0), 13.5).difference(lobes), convex_radius=0.8)
    knob = geom.extrude_chamfered(knob_shape, 0, knob_height, chamfer=0.8)
    thread = _thread(major, thread_length, d).translate((0, 0, knob_height))
    tip_radius = major - d.thread_depth_mm - 0.3
    tip = Manifold.cylinder(tip_length, tip_radius, SCREW_TIP_END_RADIUS_MM, geom.CIRCLE_SEGMENTS).translate((0, 0, knob_height + thread_length))
    return geom.union([knob, thread, tip])


def limit_nut(d: Design = DESIGN) -> Manifold:
    """Square, split nut for the limit screw, printed flat."""
    half = d.nut_size_mm / 2
    thread_radius = d.thread_major_diameter_mm / 2 + d.nut_thread_radial_clearance_mm
    body = geom.extrude_chamfered(geom.rounded(rectangle(-half, -half, half, half), convex_radius=1.0), 0, d.nut_thickness_mm, chamfer=0.6)
    bore = _thread(thread_radius, d.nut_thickness_mm + 2, d).translate((0, 0, -1))
    lead_in = Manifold.cylinder(1.4, thread_radius + 0.2, thread_radius - 1.2, geom.CIRCLE_SEGMENTS)
    lead_out = Manifold.cylinder(1.4, thread_radius - 1.2, thread_radius + 0.2, geom.CIRCLE_SEGMENTS).translate((0, 0, d.nut_thickness_mm - 1.4))
    split = geom.box((0, half + 1), (-0.5, 0.5), (-1, d.nut_thickness_mm + 1))
    return body - geom.union([bore, lead_in, lead_out, split])
