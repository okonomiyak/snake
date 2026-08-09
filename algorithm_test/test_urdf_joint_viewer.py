from pathlib import Path
import math
import tempfile
import unittest
import xml.etree.ElementTree as ET

from module_imu import GRAVITY_WORLD_M_S2, world_vector_to_local
import urdf_joint_viewer as viewer


class UrdfPreparationTest(unittest.TestCase):
    def test_discovers_snake_description_from_source_workspace(self) -> None:
        packages = viewer.discover_package_directories(viewer.REPOSITORY_ROOT)
        self.assertEqual(
            packages["snake_description"],
            (viewer.REPOSITORY_ROOT / "src/snake_description").resolve(),
        )

    def test_replaces_find_expression(self) -> None:
        result = viewer.replace_package_expressions(
            "$(find demo_description)/meshes/link.stl",
            {"demo_description": Path("/tmp/demo_description")},
        )
        self.assertEqual(result, "/tmp/demo_description/meshes/link.stl")

    def test_resolves_package_mesh_uri(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            package = Path(temporary_directory) / "demo_description"
            mesh = package / "meshes/link.stl"
            mesh.parent.mkdir(parents=True)
            mesh.touch()
            source = (
                '<robot name="demo"><link name="base"><visual><geometry>'
                '<mesh filename="package://demo_description/meshes/link.stl"/>'
                "</geometry></visual></link></robot>"
            )
            resolved = viewer.resolve_model_resources(
                source,
                Path(temporary_directory),
                {"demo_description": package},
            )
            root = ET.fromstring(resolved)
            self.assertEqual(
                root.find("./link/visual/geometry/mesh").get("filename"),
                mesh.resolve().as_posix(),
            )

    def test_removes_non_urdf_extensions_for_pybullet(self) -> None:
        source = (
            '<robot name="demo"><link name="base"/>'
            '<transmission name="motor"/><gazebo reference="base"/></robot>'
        )
        result = viewer.resolve_model_resources(source, Path.cwd(), {})
        root = ET.fromstring(result)
        self.assertIsNone(root.find("transmission"))
        self.assertIsNone(root.find("gazebo"))

    def test_select_joints_rejects_unknown_name(self) -> None:
        joints = [viewer.Joint(0, "joint1", "link1", "revolute", -1, 1, 1, 1)]
        with self.assertRaisesRegex(ValueError, "missing"):
            viewer.select_joints(joints, ["missing"])

    def test_applies_rubber_and_plastic_friction_by_link(self) -> None:
        class FakePybullet:
            def __init__(self) -> None:
                self.calls = []

            def changeDynamics(self, body_id, link_id, **kwargs) -> None:
                self.calls.append((body_id, link_id, kwargs))

        pybullet = FakePybullet()
        joints = [
            viewer.Joint(
                0, "wheel_joint", "wheel_left1_1", "revolute", 1, -1, 0, 0
            ),
            viewer.Joint(1, "lift1", "arm_pitch1_1", "revolute", -1, 1, 1, 1),
        ]
        viewer.apply_contact_properties(pybullet, 7, joints)
        self.assertEqual(
            pybullet.calls,
            [
                (
                    7,
                    -1,
                    {"lateralFriction": viewer.FDM_PLASTIC_LATERAL_FRICTION},
                ),
                (7, 0, {"lateralFriction": viewer.TIRE_LATERAL_FRICTION}),
                (
                    7,
                    1,
                    {"lateralFriction": viewer.FDM_PLASTIC_LATERAL_FRICTION},
                ),
            ],
        )

    def test_gravity_stays_down_for_level_imu(self) -> None:
        gravity_imu = world_vector_to_local(
            (0.0, 0.0, 0.0, 1.0), GRAVITY_WORLD_M_S2
        )
        self.assertEqual(gravity_imu, GRAVITY_WORLD_M_S2)

    def test_gravity_rotates_from_world_to_imu_coordinates(self) -> None:
        half_angle = math.pi / 4.0
        world_from_imu = (0.0, math.sin(half_angle), 0.0, math.cos(half_angle))
        gravity_imu = world_vector_to_local(world_from_imu, GRAVITY_WORLD_M_S2)
        self.assertAlmostEqual(gravity_imu[0], -GRAVITY_WORLD_M_S2[2], places=6)
        self.assertAlmostEqual(gravity_imu[1], 0.0, places=6)
        self.assertAlmostEqual(gravity_imu[2], 0.0, places=6)


if __name__ == "__main__":
    unittest.main()
