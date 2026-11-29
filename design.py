"""Parametric design of the jaw stretcher.

Side-view frame (the "device frame"): origin at the upper incisal edge on the
upper tray's tooth surface, +x out of the mouth, +z up, y lateral.
All lengths in mm.  Side profiles are drawn with the device fully closed.
"""

from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely.affinity
from shapely.geometry import LineString, Polygon

import geom
from kinematics import JawModel, fit_lever_pivot, rotation


def unit(vector) -> np.ndarray:
    vector = np.asarray(vector, float)
    return vector / np.linalg.norm(vector)


def direction(angle_deg: float) -> np.ndarray:
    return np.array([np.cos(np.radians(angle_deg)), np.sin(np.radians(angle_deg))])


def left_normal(vector) -> np.ndarray:
    return np.array([-vector[1], vector[0]])


def offset_point(point, vector, distance: float) -> tuple[float, float]:
    return tuple(np.asarray(point, float) + distance * np.asarray(vector, float))


def line_intersection(a1, a2, b1, b2) -> tuple[float, float]:
    """Where the line through a1 and a2 crosses the line through b1 and b2."""
    a1, a2, b1, b2 = (np.asarray(p, float) for p in (a1, a2, b1, b2))
    along_a, along_b = a2 - a1, b2 - b1
    t, _ = np.linalg.solve(np.column_stack([along_a, -along_b]), b1 - a1)
    return tuple(a1 + t * along_a)


@dataclass(frozen=True)
class Design:
    jaw: JawModel = JawModel()

    # --- opening range -------------------------------------------------------
    # Fully closed, the device is this open: the least a user must open to fit it in.
    # Every millimetre here goes into the depth of the lever tip inside the mouth.
    closed_opening_mm: float = 17.0
    max_opening_mm: float = 46.0

    # --- fits ------------------------------------------------------------------
    sliding_clearance_mm: float = 0.4  # per side; the roof of each slot prints on supports and comes out a little rough
    pin_hole_clearance_mm: float = 0.25  # on diameter; the lever shifts by this much on the pivot pin under load
    # Between the tang's top and the socket roof. Any gap lets the upper mouthpiece tip under load.
    tang_to_socket_roof_gap_mm: float = 0.2

    # --- trays -----------------------------------------------------------------
    tray_floor_mm: float = 2.4
    rim_height_mm: float = 2.6
    rim_width_mm: float = 1.6
    tray_depth_mm: float = 25.0  # how far the trays reach back from the incisal edge
    rim_edge_radius_mm: float = 0.4
    channel_width_mm: float = 12.0
    pad_thickness_mm: float = 1.6  # 1/16 in sheet
    pad_to_rim_gap_mm: float = 0.2  # all round the pad
    pad_lip_overhang_mm: float = 0.5  # each rim leans this far over the pad to hold it in
    pad_lip_squeeze_mm: float = 0.2  # how far the lips press into the edge of the pad
    # Both trays share one dental arch, midway between a typical upper and lower one, so one pad fits either.
    # It runs through the tooth centres: (depth behind the incisal edge, half-width)
    arch: tuple[tuple[float, float], ...] = ((0, 0), (1, 5.25), (3, 9.75), (6, 13.5), (9, 15.75), (13, 17.5), (17, 18.85), (21, 20.1), (25, 21.25), (30, 22.5))

    # --- lower tray hinge (bar on the tray, hook on the lever) --------------
    hinge_behind_incisal_edge_mm: float = 17.0
    hinge_bar_radius_mm: float = 2.75
    hinge_bar_centre_below_top_face_mm: float = 1.9  # the bar is flat where it meets the top face
    hook_inner_radius_mm: float = 3.1
    hook_lip_mm: float = 1.8
    hook_mouth_clearance_mm: float = 0.2  # per side, around the bar as it slides through the mouth
    hook_mouth_direction_deg: float = 195.0  # points back; the bar only fits through with the tray folded right back

    # --- plates ----------------------------------------------------------------
    lever_thickness_mm: float = 14.0
    base_cheek_mm: float = 5.0
    upper_tray_to_lever_gap_mm: float = 0.5
    base_arm_to_lever_gap_mm: float = 0.5  # closed; it only grows as the device opens

    # --- pivot and handles ---------------------------------------------------
    lever_length_mm: float = 112.0  # main pivot to the lower tray hinge
    pivot_pin_diameter_mm: float = 8.0
    pivot_to_lever_edge_mm: float = 10.5
    # The arms and handles carry most bending next to the pivot and none at the hand, so they taper.
    lever_depth_at_knee_mm: float = 20.0  # deeper would crowd the lower lip with the device closed
    lever_depth_at_pivot_mm: float = 36.0
    lever_handle_depth_mm: float = 22.0  # at the hand
    base_handle_angle_deg: float = -42.0
    base_handle_length_mm: float = 116.0
    base_handle_depth_mm: float = 20.0  # at the hand
    base_depth_at_pivot_mm: float = 36.0
    handle_gap_at_max_opening_mm: float = 5.0
    lever_handle_length_mm: float = 131.0
    hand_from_pivot_mm: float = 85.0  # middle of the squeezing hand, for force estimates
    grip_edge_radius_mm: float = 5.0  # on the outer edges of both handles, which the hand squeezes

    # --- limit screw ---------------------------------------------------------
    screw_distance_from_pivot_mm: float = 100.0
    thread_major_diameter_mm: float = 12.0
    thread_pitch_mm: float = 3.0
    thread_depth_mm: float = 1.3
    thread_is_left_handed: bool = False
    # The nut is split, so it grips the screw like a spring and the setting does not drift.
    nut_thread_radial_clearance_mm: float = 0.15
    nut_size_mm: float = 20.0
    nut_thickness_mm: float = 10.0

    # --- base head / upper mouthpiece socket ------------------------------
    head_front_x_mm: float = 19.0  # leaves about 11 mm for the lips in front of the tray, which the first print showed is plenty
    head_top_z_mm: float = 19.5
    socket_top_z_mm: float = 12.4  # with the gap below, the tang is a whole number of 0.2 mm layers tall
    socket_floor_mm: float = 2.1
    tang_length_mm: float = 24.0

    # ------------------------------------------------------------------ fits
    @property
    def slot_width_mm(self) -> float:
        return self.lever_thickness_mm + 2 * self.sliding_clearance_mm

    @property
    def pad_lip_underside_height_mm(self) -> float:
        """Height above the tray floor at which the rims start to lean over the pad; the lip rises at 45 degrees from here."""
        return self.pad_thickness_mm - self.pad_lip_squeeze_mm - self.pad_to_rim_gap_mm

    @property
    def tang_top_z_mm(self) -> float:
        return self.socket_top_z_mm - self.tang_to_socket_roof_gap_mm

    @property
    def head_rear_x_mm(self) -> float:
        return self.head_front_x_mm + self.tang_length_mm + 3.0

    @property
    def head_bottom_z_mm(self) -> float:
        return -(self.tray_floor_mm + self.socket_floor_mm)

    @property
    def mouthpiece_pin_xz(self) -> tuple[float, float]:
        return (self.head_front_x_mm + 8.0, 4.9)

    @property
    def base_width_mm(self) -> float:
        return self.slot_width_mm + 2 * self.base_cheek_mm

    @property
    def pin_hole_diameter_mm(self) -> float:
        return self.pivot_pin_diameter_mm + self.pin_hole_clearance_mm

    # ------------------------------------------------------------ kinematics
    @property
    def lower_incisal_edge_xz(self) -> np.ndarray:
        return np.array(self.jaw.lower_incisal_edge_closed_xz)

    @property
    def hinge_in_tray_xz(self) -> np.ndarray:
        """Hinge bar centre in the lower-tray frame (origin: lower incisal edge on the tooth plane)."""
        return np.array([-self.hinge_behind_incisal_edge_mm, self.tray_floor_mm - self.hinge_bar_centre_below_top_face_mm])

    def hinge_target_xz(self, opening_mm: float) -> np.ndarray:
        """Where the jaw model puts the hinge bar for a given interincisal opening."""
        return self.jaw.mandible_point(self.lower_incisal_edge_xz + self.hinge_in_tray_xz, opening_mm)

    @cached_property
    def pivot_xz(self) -> np.ndarray:
        openings = np.linspace(self.closed_opening_mm, self.max_opening_mm, 40)
        targets = np.array([self.hinge_target_xz(s) for s in openings])
        guess = targets[len(targets) // 2] + self.lever_length_mm * direction(-21)
        return fit_lever_pivot(targets, self.lever_length_mm, guess)

    def lever_angle_rad(self, opening_mm: float) -> float:
        """Polar angle about the pivot of the hinge bar, for the opening the scale reports."""
        target = self.hinge_target_xz(opening_mm) - self.pivot_xz
        return float(np.arctan2(target[1], target[0]))

    @property
    def scale_first_tick_mm(self) -> int:
        return 2 * int(np.ceil(self.closed_opening_mm / 2))

    def lever_rotation_rad(self, opening_mm: float) -> float:
        """Lever rotation from the closed pose (positive = opening)."""
        return self.lever_angle_rad(opening_mm) - self.lever_angle_rad(self.closed_opening_mm)

    @property
    def max_lever_rotation_rad(self) -> float:
        return self.lever_rotation_rad(self.max_opening_mm)

    def hinge_xz(self, opening_mm: float) -> np.ndarray:
        """Actual hinge bar centre (on the lever's circle)."""
        return self.pivot_xz + self.lever_length_mm * np.array([np.cos(a := self.lever_angle_rad(opening_mm)), np.sin(a)])

    def tray_tilt_rad(self, opening_mm: float) -> float:
        """Tilt of the lower tray when it lies flat on the lower teeth."""
        return self.jaw.jaw_angle_rad(opening_mm)

    def path_error_mm(self, opening_mm: float) -> float:
        return float(np.linalg.norm(self.hinge_xz(opening_mm) - self.hinge_target_xz(opening_mm)))

    # ------------------------------------------------------------ directions
    @property
    def base_handle_direction(self) -> np.ndarray:
        return direction(self.base_handle_angle_deg)

    @property
    def lever_handle_direction_closed(self) -> np.ndarray:
        return rotation(-self.max_lever_rotation_rad) @ self.base_handle_direction

    @property
    def closed_hinge_xz(self) -> np.ndarray:
        return self.hinge_xz(self.closed_opening_mm)

    # ----------------------------------------------------------- lever outline
    @cached_property
    def lever_top_edge(self) -> list[tuple[float, float]]:
        """Lever top edge from the hinge to the tangent point below the pivot (closed pose)."""
        top_z = -(self.tray_floor_mm + self.upper_tray_to_lever_gap_mm)
        # the top edge steps down under the base head and runs parallel to the base arm, a gap below it
        gap = self.base_arm_to_lever_gap_mm
        under_head = (self.head_front_x_mm, self.head_bottom_z_mm - gap)
        # where the base's underside turns down to the pivot; the lever's knee is far enough out to clear the lower lip
        base_knee = np.array([self.head_front_x_mm + 14.0, self.head_bottom_z_mm - 4.5])
        knee = base_knee - (0.0, gap)
        # the straight run to the pivot is tangent to a circle of radius pivot_to_lever_edge around it
        to_pivot = self.pivot_xz - knee
        distance = np.linalg.norm(to_pivot)
        tangent_angle = np.arctan2(to_pivot[1], to_pivot[0]) - np.arcsin(self.pivot_to_lever_edge_mm / distance)
        run = np.sqrt(distance**2 - self.pivot_to_lever_edge_mm**2)
        tangent_point = knee + run * np.array([np.cos(tangent_angle), np.sin(tangent_angle)])
        return [(self.closed_hinge_xz[0] - 1.0, top_z), (self.head_front_x_mm - 4.0, top_z), under_head, tuple(knee), tuple(tangent_point)]

    @property
    def lever_arm_direction(self) -> np.ndarray:
        """Unit vector along the lever arm towards the pivot (closed pose)."""
        return unit(np.subtract(self.lever_top_edge[-1], self.lever_top_edge[-2]))

    @property
    def lever_arm_down(self) -> np.ndarray:
        """Unit vector square to the lever arm, away from the base (closed pose)."""
        normal = left_normal(self.lever_arm_direction)
        return -normal if normal[1] > 0 else normal

    @property
    def lever_arm_end(self) -> tuple[float, float]:
        """On the lever's top edge, just past the pivot (closed pose)."""
        return offset_point(self.lever_top_edge[-1], self.lever_arm_direction, 10.0)

    @property
    def lever_handle_down(self) -> np.ndarray:
        """Unit vector square to the lever handle, away from the base (closed pose)."""
        normal = left_normal(self.lever_handle_direction_closed)
        return normal if normal[1] < 0 else -normal

    def lever_handle_point(self, from_pivot_mm: float, depth_mm: float = 0.0) -> tuple[float, float]:
        """A point on the lever handle, measured along it from the pivot and outwards from its inner edge (closed pose)."""
        inner_edge = offset_point(self.pivot_xz, self.lever_handle_down, self.pivot_to_lever_edge_mm)
        return offset_point(offset_point(inner_edge, self.lever_handle_direction_closed, from_pivot_mm), self.lever_handle_down, depth_mm)

    @cached_property
    def lever_outer_edge(self) -> list[tuple[float, float]]:
        """Outer edge of the lever's arm and handle, from the knee to the end of the handle (closed pose)."""
        knee_outer = offset_point(self.lever_top_edge[3], self.lever_arm_down, self.lever_depth_at_knee_mm)
        arm_outer_end = offset_point(self.lever_arm_end, self.lever_arm_down, self.lever_depth_at_pivot_mm)
        handle_outer_start = self.lever_handle_point(-10.0, self.lever_depth_at_pivot_mm)
        handle_outer_at_hand = self.lever_handle_point(self.hand_from_pivot_mm, self.lever_handle_depth_mm)
        # the outer edges of arm and handle run on until they meet, away from the base
        outer_corner = line_intersection(knee_outer, arm_outer_end, handle_outer_at_hand, handle_outer_start)
        handle_outer_end = self.lever_handle_point(self.lever_handle_length_mm, self.lever_handle_depth_mm)
        return [knee_outer, outer_corner, handle_outer_at_hand, handle_outer_end]

    @property
    def lever_grip_edge(self) -> list[tuple[float, float]]:
        """The part of the lever's outer edge that the hand squeezes (closed pose)."""
        return self.lever_outer_edge[1:]

    def _tray_top_line_z(self, x: float) -> float:
        """Top face of the lower tray in the closed pose, as z(x)."""
        tilt = self.tray_tilt_rad(self.closed_opening_mm)
        normal = np.array([np.sin(tilt), np.cos(tilt)])
        on_face = self.closed_hinge_xz + self.hinge_bar_centre_below_top_face_mm * normal
        return on_face[1] - np.tan(tilt) * (x - on_face[0])

    @property
    def _hook_mouth_edges_mm(self) -> tuple[float, float]:
        """Distances from the hinge centre to the mouth's two edges: flat side of the bar, round side."""
        return (
            self.hinge_bar_centre_below_top_face_mm + self.hook_mouth_clearance_mm,
            self.hinge_bar_radius_mm + self.hook_mouth_clearance_mm,
        )

    @property
    def tray_fitting_tilt_deg(self) -> float:
        """Tilt of the tray relative to the lever tip at which the hinge bar passes the hook mouth."""
        return 90.0 - (self.hook_mouth_direction_deg + 90.0 - 360.0)

    @cached_property
    def hook_shape(self):
        flat_edge, round_edge = self._hook_mouth_edges_mm
        start = self.hook_mouth_direction_deg + 90 - np.degrees(np.arccos(flat_edge / self.hook_inner_radius_mm))
        end = self.hook_mouth_direction_deg - 90 + np.degrees(np.arccos(round_edge / self.hook_inner_radius_mm)) + 360
        return geom.ring_sector(self.closed_hinge_xz, self.hook_inner_radius_mm, self.hook_inner_radius_mm + self.hook_lip_mm, start, end)

    @cached_property
    def hook_mouth_shape(self):
        flat_edge, round_edge = self._hook_mouth_edges_mm
        out = direction(self.hook_mouth_direction_deg)
        flat_side = direction(self.hook_mouth_direction_deg + 90)
        hinge = self.closed_hinge_xz
        return geom.polygon(
            [hinge + flat_edge * flat_side, hinge + flat_edge * flat_side + 12 * out, hinge - round_edge * flat_side + 12 * out, hinge - round_edge * flat_side]
        )

    @cached_property
    def lever_profile(self):
        d = self
        pivot = d.pivot_xz
        top = d.lever_top_edge
        hinge = d.closed_hinge_xz
        knee_outer, outer_corner, handle_outer_at_hand, handle_outer_end = d.lever_outer_edge
        arm_end = d.lever_arm_end

        # mouth and lip zone: flat on top, resting on the lower tray underneath
        rest_clearance = 0.3
        mouth = [
            top[0],
            top[1],
            top[2],
            top[3],
            knee_outer,
            (9.0, d._tray_top_line_z(9.0) + rest_clearance),
            (hinge[0] + 2.0, d._tray_top_line_z(hinge[0] + 2.0) + rest_clearance),
            (hinge[0] - 1.0, hinge[1] + 1.0),
        ]
        handle_start = d.lever_handle_point(-10.0)
        arm_band = [top[3], arm_end, outer_corner, knee_outer]
        handle_band = [handle_start, d.lever_handle_point(d.lever_handle_length_mm), handle_outer_end, handle_outer_at_hand, outer_corner]
        corner_fill = [pivot, arm_end, outer_corner, handle_start]
        neck_direction = unit(d.lever_arm_down + d.lever_handle_down)
        hump = geom.union_2d([geom.circle(pivot, 9.5), geom.capsule(pivot, offset_point(pivot, neck_direction, 16.0), 19.0)])

        body = geom.union_2d([geom.polygon(mouth), geom.polygon(arm_band), geom.polygon(handle_band), geom.polygon(corner_fill), hump])
        body = geom.rounded(body, convex_radius=2.0, concave_radius=3.0)
        # keep the thin tip and the hook crisp
        tip = geom.polygon(mouth).intersection(geom.polygon([(-40, 0), (8, 0), (8, -30), (-40, -30)]))
        body = geom.union_2d([body, geom.rounded(tip, convex_radius=0.6)])
        body = body.difference(geom.circle(hinge, d.hook_inner_radius_mm))
        body = geom.union_2d([body, d.hook_shape]).difference(d.hook_mouth_shape)
        return geom.union_2d([body, d.scale_tab_shape])

    # ------------------------------------------------------------------ scale
    @property
    def scale_pointer_radius_mm(self) -> float:
        return self.scale_tab_inner_radius_mm - 0.8

    @property
    def scale_pointer_angle_deg(self) -> float:
        """Polar angle about the pivot of the pointer tip at the end of the base handle."""
        below = np.degrees(np.arcsin(self.handle_gap_offset_mm / self.scale_pointer_radius_mm))
        return self.base_handle_angle_deg - below

    @property
    def scale_pointer_shape(self):
        along, up = self.base_handle_direction, self.base_handle_up
        tip = self.pivot_xz + self.scale_pointer_radius_mm * direction(self.scale_pointer_angle_deg)
        return geom.rounded(geom.polygon([tip, tip - 6.0 * along, tip - 6.0 * along + 5.0 * up, tip - 2.5 * along + 3.2 * up]), convex_radius=0.3)

    @property
    def handle_gap_offset_mm(self) -> float:
        """Perpendicular distance from the pivot to the base handle's lower edge."""
        return self.pivot_to_lever_edge_mm - self.handle_gap_at_max_opening_mm

    scale_tab_inner_radius_mm: float = 119.0
    scale_tab_outer_radius_mm: float = 131.0

    @cached_property
    def scale_tab_shape(self):
        handle_angle = np.degrees(np.arctan2(*self.lever_handle_direction_closed[::-1]))
        bottom = handle_angle - np.degrees(np.arcsin((self.pivot_to_lever_edge_mm + 4.0) / self.scale_tab_inner_radius_mm))
        tab = geom.ring_sector(self.pivot_xz, self.scale_tab_inner_radius_mm, self.scale_tab_outer_radius_mm, bottom, self.scale_pointer_angle_deg + 1.2, 0.5)
        return geom.rounded(tab, convex_radius=1.0)

    def scale_tick_angle_deg(self, opening_mm: float) -> float:
        """Polar angle about the pivot, in the lever's closed pose, of the tick for an opening."""
        return self.scale_pointer_angle_deg - np.degrees(self.lever_rotation_rad(opening_mm))

    @cached_property
    def scale_engraving(self):
        d = self
        shapes = []
        for opening in range(d.scale_first_tick_mm, int(d.max_opening_mm) + 1, 2):
            angle = d.scale_tick_angle_deg(opening)
            length = 5.0 if opening % 10 == 0 else 2.6
            inner = d.pivot_xz + d.scale_tab_inner_radius_mm * direction(angle)
            outer = d.pivot_xz + (d.scale_tab_inner_radius_mm + length) * direction(angle)
            shapes.append(LineString([inner, outer]).buffer(0.3, cap_style="flat"))
            if opening % 10 == 0:
                label = geom.text_shape(str(opening), 4.2)
                width = label.bounds[2]
                label = shapely.affinity.translate(label, -width / 2, -2.1)
                label = shapely.affinity.rotate(label, angle + 90, origin=(0, 0))  # upright with the handles pointing down
                centre = d.pivot_xz + (d.scale_tab_inner_radius_mm + 8.2) * direction(angle)
                shapes.append(shapely.affinity.translate(label, *centre))
        return geom.union_2d(shapes).intersection(d.scale_tab_shape.buffer(-0.5))

    # ------------------------------------------------------------ base outline
    @property
    def screw_axis_point_xz(self) -> np.ndarray:
        return self.pivot_xz + self.screw_distance_from_pivot_mm * self.base_handle_direction

    @property
    def base_handle_up(self) -> np.ndarray:
        normal = left_normal(self.base_handle_direction)
        return normal if normal[1] > 0 else -normal

    @property
    def screw_boss_depth_mm(self) -> float:
        """Boss under the base handle; it meets the lever handle at maximum opening (hard stop)."""
        return self.handle_gap_at_max_opening_mm

    def base_handle_point(self, from_pivot_mm: float, above_pivot_mm: float) -> tuple[float, float]:
        """A point measured along the base handle from the pivot, and square to it."""
        return offset_point(offset_point(self.pivot_xz, self.base_handle_up, above_pivot_mm), self.base_handle_direction, from_pivot_mm)

    @property
    def base_grip_edge(self) -> list[tuple[float, float]]:
        """Outer edge of the base handle, which the hand squeezes, from level with the pivot to the end."""
        top_at_hand_mm = self.base_handle_depth_mm - self.handle_gap_offset_mm
        return [
            self.base_handle_point(-8.0, self.base_depth_at_pivot_mm - self.handle_gap_offset_mm),
            self.base_handle_point(self.hand_from_pivot_mm, top_at_hand_mm),
            self.base_handle_point(self.base_handle_length_mm, top_at_hand_mm),
        ]

    @cached_property
    def base_profile(self):
        d = self
        pivot = d.pivot_xz
        handle = d.base_handle_direction
        up = d.base_handle_up

        head = geom.polygon(
            [
                (d.head_front_x_mm, d.head_bottom_z_mm),
                (d.head_front_x_mm, 12.5),
                (d.head_front_x_mm + 7.0, d.head_top_z_mm),
                (d.head_rear_x_mm, d.head_top_z_mm),
                (d.head_rear_x_mm, d.head_bottom_z_mm),
            ]
        )
        lever_gap = d.base_arm_to_lever_gap_mm
        lever_top = LineString(d.lever_top_edge[2:] + [offset_point(d.lever_top_edge[-1], d.lever_arm_direction, 14.0)])
        arm_bottom = list(lever_top.offset_curve(lever_gap if lever_top.offset_curve(1).centroid.y > lever_top.centroid.y else -lever_gap).coords)
        if arm_bottom[0][0] > arm_bottom[-1][0]:
            arm_bottom.reverse()
        handle_top_start, handle_top_at_hand, handle_end_top = d.base_grip_edge
        arm = geom.polygon(
            [(d.head_front_x_mm + 2.0, d.head_bottom_z_mm), (d.head_rear_x_mm, d.head_top_z_mm), handle_top_start]
            + [offset_point(pivot, up, -2.0)]
            + arm_bottom[::-1]
        )
        handle_end_bottom = d.base_handle_point(d.base_handle_length_mm, -d.handle_gap_offset_mm)
        handle_band = geom.polygon(
            [
                handle_top_start,
                handle_top_at_hand,
                handle_end_top,
                handle_end_bottom,
                d.base_handle_point(-6.0, -d.handle_gap_offset_mm),
            ]
        )
        boss_centre = offset_point(d.screw_axis_point_xz, up, -d.handle_gap_offset_mm - d.screw_boss_depth_mm / 2)
        boss = geom.polygon(
            [
                offset_point(offset_point(boss_centre, handle, -13.0), up, d.screw_boss_depth_mm / 2 + 1.0),
                offset_point(offset_point(boss_centre, handle, 13.0), up, d.screw_boss_depth_mm / 2 + 1.0),
                offset_point(offset_point(boss_centre, handle, 10.0), up, -d.screw_boss_depth_mm / 2),
                offset_point(offset_point(boss_centre, handle, -10.0), up, -d.screw_boss_depth_mm / 2),
            ]
        )
        pivot_boss = geom.circle(pivot, 10.2)
        body = geom.union_2d([head, arm, handle_band, pivot_boss])
        body = geom.rounded(body, convex_radius=2.0, concave_radius=3.0)
        return geom.union_2d([body, boss, d.scale_pointer_shape])

    def lever_profile_at(self, rotation_rad: float):
        return geom.rotated(self.lever_profile, rotation_rad, self.pivot_xz)

    @cached_property
    def pivot_pocket_shape(self):
        """Space inside the base swept by the lever's pivot hump over its whole travel."""
        d = self
        angles = np.linspace(-np.radians(1.0), d.max_lever_rotation_rad + np.radians(1.5), 30)
        swept = geom.union_2d([d.lever_profile_at(a) for a in angles])
        near_pivot = geom.circle(d.pivot_xz, 30.0)
        return swept.intersection(near_pivot).buffer(0.5, quad_segs=8).intersection(d.base_profile.buffer(1.0))


DESIGN = Design()
