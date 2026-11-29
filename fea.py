"""Linear-elastic finite elements on a printed part, voxelised into cubes, with loads and supports on surface patches.

The part is modelled as printed: solid PETG within the walls and the top and bottom shells, and softer infill inside.
Voxels make meshing robust for any shape the boolean operations produce.
"""

from dataclasses import dataclass
from typing import Callable

import numpy as np
import pyamg
import scipy.sparse as sparse
from manifold3d import Manifold
from matplotlib.path import Path
from scipy import ndimage
from skfem import Basis, ElementHex1, ElementVector, FacetBasis, Functional, LinearForm, MeshHex, asm
from skfem.models.elasticity import lame_parameters, linear_elasticity

PETG_YOUNGS_MODULUS_MPA = 2000.0
PETG_POISSON_RATIO = 0.38
# scikit-fem's corner order for a hexahedron
HEX_CORNER_OFFSETS = np.array([(0, 0, 0), (0, 1, 0), (1, 0, 0), (0, 0, 1), (1, 1, 0), (0, 1, 1), (1, 0, 1), (1, 1, 1)])


@dataclass(frozen=True)
class PrintSettings:
    wall_mm: float  # wall loops x line width
    shell_mm: float  # top or bottom shell layers x layer height
    infill_density: float

    @property
    def infill_relative_stiffness(self) -> float:
        """Gyroid is a sheet lattice; its stiffness scales roughly with density to the power 1.5."""
        return self.infill_density**1.5


# Predicate on surface facets, given their centres and outward unit normals as (3, n) arrays.
FacetPredicate = Callable[[np.ndarray, np.ndarray], np.ndarray]


@dataclass(frozen=True)
class Support:
    """Holds a surface patch: fully, or only along one direction (a frictionless contact)."""

    where: FacetPredicate
    direction: tuple[float, float, float] | None = None


@dataclass(frozen=True)
class Load:
    """A force spread evenly over the area of a surface patch."""

    where: FacetPredicate
    force_N: tuple[float, float, float]


def voxelise(solid: Manifold, voxel_mm: float) -> tuple[np.ndarray, np.ndarray]:
    """Occupancy of a grid of cubes (true where the cube's centre is inside), and the grid's lowest corner."""
    x_min, y_min, z_min, x_max, y_max, z_max = solid.bounding_box()
    origin = np.array([x_min, y_min, z_min]) - voxel_mm
    counts = np.ceil((np.array([x_max, y_max, z_max]) - origin) / voxel_mm).astype(int) + 1
    centres = [origin[axis] + (np.arange(counts[axis]) + 0.5) * voxel_mm for axis in range(3)]
    x, y = np.meshgrid(centres[0], centres[1], indexing="ij")
    points = np.column_stack([x.ravel(), y.ravel()])
    occupied = np.zeros(counts, dtype=bool)
    for k, z in enumerate(centres[2]):
        inside = np.zeros(len(points), dtype=bool)
        for ring in solid.slice(z).to_polygons():
            inside ^= Path(ring).contains_points(points)  # even-odd: holes cancel
        occupied[:, :, k] = inside.reshape(x.shape)
    return occupied, origin


class PartModel:
    def __init__(self, solid: Manifold, print_up_axis: int, settings: PrintSettings, voxel_mm: float = 0.75):
        occupied, origin = voxelise(solid, voxel_mm)
        self.voxel_mm = voxel_mm
        self.mesh = _hex_mesh(occupied, origin, voxel_mm)
        self.element = ElementVector(ElementHex1())
        self.basis = Basis(self.mesh, self.element)
        self.relative_stiffness = _relative_stiffness(occupied, print_up_axis, voxel_mm, settings)
        self.stiffness = _assemble_stiffness(self.basis, self.relative_stiffness, voxel_mm)
        self.dof_component = np.empty(self.basis.N, dtype=int)
        for component in range(3):
            self.dof_component[self.basis.nodal_dofs[component]] = component
        self._boundary = self.mesh.boundary_facets()
        self._boundary_centres = self.mesh.p[:, self.mesh.facets[:, self._boundary]].mean(axis=1)
        self._boundary_normals = self._outward_normals(self._boundary)

    def _outward_normals(self, facets: np.ndarray) -> np.ndarray:
        corners = self.mesh.p[:, self.mesh.facets[:, facets]]  # (3, 4, n), corners of axis-aligned squares
        spread = corners.max(axis=1) - corners.min(axis=1)
        axis = np.argmin(spread, axis=0)  # the facet is flat along this axis
        element_centres = self.mesh.p[:, self.mesh.t[:, self.mesh.f2t[0, facets]]].mean(axis=1)
        facet_centres = corners.mean(axis=1)
        normals = np.zeros((3, len(facets)))
        columns = np.arange(len(facets))
        normals[axis, columns] = np.sign(facet_centres[axis, columns] - element_centres[axis, columns])
        return normals

    def facets(self, where: FacetPredicate) -> np.ndarray:
        facets = self._boundary[where(self._boundary_centres, self._boundary_normals)]
        assert len(facets), "a surface patch selects no facets"
        return facets

    def _patch_basis(self, where: FacetPredicate) -> tuple[FacetBasis, float]:
        patch = FacetBasis(self.mesh, self.element, facets=self.facets(where))
        area_mm2 = Functional(lambda w: 1.0 + 0.0 * w.x[0]).assemble(patch)
        return patch, area_mm2

    def patch_centroid(self, where: FacetPredicate) -> np.ndarray:
        patch, area_mm2 = self._patch_basis(where)
        return np.array([Functional(lambda w, i=i: w.x[i]).assemble(patch) for i in range(3)]) / area_mm2

    def solve(self, supports: list[Support], loads: list[Load]) -> np.ndarray:
        """Displacement of every degree of freedom, in mm."""
        force = np.zeros(self.basis.N)
        for load in loads:
            patch, area_mm2 = self._patch_basis(load.where)
            traction = np.asarray(load.force_N, float) / area_mm2
            force += asm(LinearForm(lambda v, w: sum(traction[i] * v[i] for i in range(3))), patch)

        fixed: list[np.ndarray] = []
        directions_at_point: dict[tuple[int, int, int], list[np.ndarray]] = {}
        for support in supports:
            dofs = self.basis.get_dofs(self.facets(support.where)).all()
            if support.direction is None:
                fixed.append(dofs)
                continue
            for triple in self._dofs_by_location(dofs):
                directions_at_point.setdefault(tuple(triple), []).append(np.asarray(support.direction, float))

        # Where a point is held along some directions only, its degrees of freedom are turned into a frame
        # whose first axes are those directions; holding a direction then means fixing one degree of freedom.
        rows, cols, values = [np.arange(self.basis.N)], [np.arange(self.basis.N)], [np.ones(self.basis.N)]
        turned = np.zeros(self.basis.N, dtype=bool)
        for triple, directions in directions_at_point.items():
            frame, _ = np.linalg.qr(np.column_stack(directions + [np.eye(3)]))
            held = np.linalg.matrix_rank(np.column_stack(directions))
            triple = np.array(triple)
            turned[triple] = True
            rows.append(np.repeat(triple, 3))
            cols.append(np.tile(triple, 3))
            values.append(frame[:, :3].ravel())
            fixed.append(triple[:held])
        rows[0], cols[0], values[0] = rows[0][~turned], cols[0][~turned], values[0][~turned]
        to_global = sparse.csr_matrix((np.concatenate(values), (np.concatenate(rows), np.concatenate(cols))), shape=(self.basis.N, self.basis.N))

        stiffness = (to_global.T @ self.stiffness @ to_global).tocsr()
        fixed_dofs = np.unique(np.concatenate(fixed)) if fixed else np.array([], dtype=int)
        free = np.setdiff1d(np.arange(self.basis.N), fixed_dofs)
        reduced = stiffness[free][:, free].tocsr()
        rigid_body_modes = (to_global.T @ self._rigid_body_modes())[free]
        solver = pyamg.smoothed_aggregation_solver(reduced, B=rigid_body_modes, symmetry="symmetric", smooth=("energy", {"krylov": "cg"}), max_coarse=500)
        local = np.zeros(self.basis.N)
        residuals: list[float] = []
        local[free] = solver.solve((to_global.T @ force)[free], tol=1e-8, accel="cg", maxiter=1000, residuals=residuals)
        assert residuals[-1] <= 1e-6 * residuals[0], "the elastic solve did not converge"
        return to_global @ local

    def mean_displacement(self, displacement: np.ndarray, where: FacetPredicate) -> np.ndarray:
        """Area-weighted mean displacement of a surface patch, in mm."""
        patch, area_mm2 = self._patch_basis(where)
        field = patch.interpolate(displacement)
        return np.array([Functional(lambda w, i=i: w.u[i]).assemble(patch, u=field) for i in range(3)]) / area_mm2

    def _dofs_by_location(self, dofs: np.ndarray) -> np.ndarray:
        """Group degrees of freedom into (x, y, z) triples at the same node."""
        nodes = np.unique(np.nonzero(np.isin(self.basis.nodal_dofs, dofs))[1])
        return self.basis.nodal_dofs[:, nodes].T

    def _rigid_body_modes(self) -> np.ndarray:
        x = self.basis.doflocs
        component = self.dof_component
        modes = np.zeros((self.basis.N, 6))
        for axis in range(3):
            modes[component == axis, axis] = 1.0
        # rotations about x, y and z: u = omega x r
        for mode, (a, b) in enumerate(((1, 2), (2, 0), (0, 1)), start=3):
            modes[component == a, mode] = -x[b, component == a]
            modes[component == b, mode] = x[a, component == b]
        return modes


def _hex_mesh(occupied: np.ndarray, origin: np.ndarray, voxel_mm: float) -> MeshHex:
    cells = np.argwhere(occupied)
    corners = cells[:, None, :] + HEX_CORNER_OFFSETS[None, :, :]  # (cells, 8, 3) grid indices
    shape = np.array(occupied.shape) + 1
    flat = np.ravel_multi_index(corners.reshape(-1, 3).T, shape)
    used, node_of_corner = np.unique(flat, return_inverse=True)
    points = origin[:, None] + voxel_mm * np.array(np.unravel_index(used, shape), dtype=float)
    return MeshHex(points, node_of_corner.reshape(-1, 8).T)


def _relative_stiffness(occupied: np.ndarray, print_up_axis: int, voxel_mm: float, settings: PrintSettings) -> np.ndarray:
    """Per occupied voxel, in the order of _hex_mesh: 1 within the walls or shells, the infill's relative stiffness elsewhere.

    Walls follow every edge of each printed layer; shells cover every face that looks up or down in print.
    """
    layers = np.moveaxis(occupied, print_up_axis, 0)
    in_plane_mm = np.stack([ndimage.distance_transform_edt(layer) for layer in layers]) * voxel_mm
    padded = np.pad(layers, ((1, 1), (0, 0), (0, 0)))
    to_empty_below = ndimage.distance_transform_edt(padded, sampling=(1, 1e6, 1e6))[1:-1]
    vertical_mm = to_empty_below * voxel_mm
    solid = (in_plane_mm <= settings.wall_mm + voxel_mm / 2) | (vertical_mm <= settings.shell_mm + voxel_mm / 2)
    relative = np.where(solid, 1.0, settings.infill_relative_stiffness)
    return np.moveaxis(relative, 0, print_up_axis)[occupied]


def _assemble_stiffness(basis: Basis, relative_stiffness: np.ndarray, voxel_mm: float) -> sparse.csr_matrix:
    """Every element is the same cube, so one element matrix, scaled per voxel, makes the whole matrix."""
    cube = MeshHex(voxel_mm * HEX_CORNER_OFFSETS.T.astype(float), np.arange(8)[:, None])
    cube_basis = Basis(cube, basis.elem)
    local = cube_basis.element_dofs[:, 0]
    element_matrix = asm(linear_elasticity(*lame_parameters(PETG_YOUNGS_MODULUS_MPA, PETG_POISSON_RATIO)), cube_basis).toarray()[np.ix_(local, local)]
    dofs = basis.element_dofs
    size = len(dofs)
    rows = np.repeat(dofs, size, axis=0).ravel()
    cols = np.tile(dofs, (size, 1)).ravel()
    values = (element_matrix.ravel()[:, None] * relative_stiffness[None, :]).ravel()
    return sparse.csr_matrix((values, (rows, cols)), shape=(basis.N, basis.N))
