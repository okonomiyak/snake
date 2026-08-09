#!/usr/bin/env python3
"""Load the snake Xacro/URDF in PyBullet and exercise its joints."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
from typing import Iterator, Sequence
import xml.etree.ElementTree as ET

try:
    from .module_imu import (
        GRAVITY_WORLD_M_S2,
        ImuSample,
        ImuVisualizer,
        MODULE_LINK_NAMES,
        ModuleImuArray,
    )
except ImportError:  # Support direct execution: python urdf_joint_viewer.py
    from module_imu import (
        GRAVITY_WORLD_M_S2,
        ImuSample,
        ImuVisualizer,
        MODULE_LINK_NAMES,
        ModuleImuArray,
    )


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = REPOSITORY_ROOT / "src/snake_description/urdf/snake.xacro"
PACKAGE_EXPRESSION = re.compile(
    r"\$\((?:find|find-pkg-share)\s+([A-Za-z_][A-Za-z0-9_]*)\)"
)
PACKAGE_URI = re.compile(r"^package://([^/]+)/(.+)$")
SIMULATION_TIMESTEP_S = 1.0 / 240.0
TIRE_LATERAL_FRICTION = 0.9
FDM_PLASTIC_LATERAL_FRICTION = 0.5


@dataclass(frozen=True)
class Joint:
    index: int
    name: str
    link_name: str
    kind: str
    lower: float
    upper: float
    max_force: float
    max_velocity: float

    @property
    def is_continuous(self) -> bool:
        return self.kind == "revolute" and self.lower > self.upper

    @property
    def is_movable(self) -> bool:
        return self.kind != "fixed"


def _dependency_error(package: str) -> RuntimeError:
    return RuntimeError(
        f"Python package '{package}' is not installed. Run: "
        "python3 -m pip install -r algorithm_test/requirements.txt"
    )


def discover_package_directories(repository_root: Path) -> dict[str, Path]:
    """Find ROS packages in a source workspace without requiring a build."""
    packages: dict[str, Path] = {}
    src = repository_root / "src"
    if src.is_dir():
        for manifest in src.glob("*/package.xml"):
            try:
                name = ET.parse(manifest).getroot().findtext("name")
            except (ET.ParseError, OSError):
                continue
            if name:
                packages[name.strip()] = manifest.parent.resolve()

    ros_package_path = os.environ.get("ROS_PACKAGE_PATH", "")
    for root_text in filter(None, ros_package_path.split(os.pathsep)):
        root = Path(root_text).expanduser()
        if not root.is_dir():
            continue
        for manifest in root.glob("*/package.xml"):
            try:
                name = ET.parse(manifest).getroot().findtext("name")
            except (ET.ParseError, OSError):
                continue
            if name:
                packages.setdefault(name.strip(), manifest.parent.resolve())

    try:
        from ament_index_python.packages import (  # type: ignore[import-not-found]
            get_package_share_directory,
        )
    except ImportError:
        get_package_share_directory = None

    if get_package_share_directory is not None:
        referenced_names = {"snake_description"}
        for name in referenced_names:
            if name in packages:
                continue
            try:
                packages[name] = Path(get_package_share_directory(name)).resolve()
            except Exception:  # Ament uses package-specific exception classes.
                pass
    return packages


def replace_package_expressions(
    source: str, package_directories: dict[str, Path]
) -> str:
    """Resolve Xacro ``$(find package)`` expressions from the source tree."""

    def replacement(match: re.Match[str]) -> str:
        package_name = match.group(1)
        try:
            return package_directories[package_name].as_posix()
        except KeyError as exc:
            raise RuntimeError(
                f"ROS package '{package_name}' referenced by Xacro was not found"
            ) from exc

    return PACKAGE_EXPRESSION.sub(replacement, source)


def expand_xacro(model_path: Path, package_directories: dict[str, Path]) -> str:
    try:
        import xacro  # type: ignore[import-not-found]
    except ImportError as exc:
        raise _dependency_error("xacro") from exc

    source = model_path.read_text(encoding="utf-8")
    source = replace_package_expressions(source, package_directories)

    # Keep the same directory contents visible so relative xacro:include paths work.
    with tempfile.TemporaryDirectory(prefix="xacro_source_") as temporary_directory:
        shadow_directory = Path(temporary_directory) / "source"
        shadow_directory.mkdir()
        for child in model_path.parent.iterdir():
            if child != model_path:
                (shadow_directory / child.name).symlink_to(
                    child, target_is_directory=child.is_dir()
                )
        shadow_model = shadow_directory / model_path.name
        shadow_model.write_text(source, encoding="utf-8")
        try:
            document = xacro.process_file(str(shadow_model))
        except Exception as exc:
            raise RuntimeError(f"Failed to expand Xacro '{model_path}': {exc}") from exc
        return document.toxml()


def _resolve_file_reference(
    reference: str,
    model_directory: Path,
    package_directories: dict[str, Path],
) -> str:
    package_match = PACKAGE_URI.match(reference)
    if package_match:
        package_name, relative_path = package_match.groups()
        try:
            resolved = package_directories[package_name] / relative_path
        except KeyError as exc:
            raise RuntimeError(
                f"ROS package '{package_name}' in URI '{reference}' was not found"
            ) from exc
    elif reference.startswith("file://"):
        resolved = Path(reference.removeprefix("file://"))
    else:
        path = Path(reference)
        resolved = path if path.is_absolute() else model_directory / path

    resolved = resolved.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Model resource does not exist: {resolved}")
    return resolved.as_posix()


def resolve_model_resources(
    urdf_xml: str,
    model_directory: Path,
    package_directories: dict[str, Path],
) -> str:
    """Convert package/relative mesh paths to paths PyBullet can load."""
    try:
        root = ET.fromstring(urdf_xml)
    except ET.ParseError as exc:
        raise RuntimeError(f"Expanded URDF is invalid XML: {exc}") from exc

    # PyBullet only consumes URDF. Gazebo extensions and ros_control
    # transmissions can make its lightweight XML importer reject the file.
    for element in list(root):
        if element.tag in {"gazebo", "transmission"}:
            root.remove(element)

    for mesh in root.iter("mesh"):
        filename = mesh.get("filename")
        if filename:
            mesh.set(
                "filename",
                _resolve_file_reference(
                    filename, model_directory, package_directories
                ),
            )
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


@contextmanager
def prepared_urdf(model_path: Path) -> Iterator[Path]:
    """Yield a temporary, standalone URDF generated from URDF or Xacro input."""
    model_path = model_path.expanduser().resolve()
    if not model_path.is_file():
        raise FileNotFoundError(f"Model file does not exist: {model_path}")

    package_directories = discover_package_directories(REPOSITORY_ROOT)
    suffix = model_path.suffix.lower()
    if suffix in {".xacro", ".xml"} or model_path.name.endswith(".urdf.xacro"):
        urdf_xml = expand_xacro(model_path, package_directories)
    elif suffix == ".urdf":
        urdf_xml = model_path.read_text(encoding="utf-8")
    else:
        raise ValueError("Model must be a .urdf, .xacro, or .urdf.xacro file")

    urdf_xml = resolve_model_resources(
        urdf_xml, model_path.parent, package_directories
    )
    with tempfile.TemporaryDirectory(prefix="pybullet_urdf_") as temporary_directory:
        output = Path(temporary_directory) / "model.urdf"
        output.write_text(urdf_xml, encoding="utf-8")
        yield output


def import_pybullet():
    try:
        import pybullet  # type: ignore[import-not-found]
    except ImportError as exc:
        raise _dependency_error("pybullet") from exc
    return pybullet


def read_joints(pybullet, body_id: int) -> list[Joint]:
    type_names = {
        pybullet.JOINT_REVOLUTE: "revolute",
        pybullet.JOINT_PRISMATIC: "prismatic",
        pybullet.JOINT_SPHERICAL: "spherical",
        pybullet.JOINT_PLANAR: "planar",
        pybullet.JOINT_FIXED: "fixed",
    }
    joints = []
    for index in range(pybullet.getNumJoints(body_id)):
        info = pybullet.getJointInfo(body_id, index)
        joints.append(
            Joint(
                index=index,
                name=info[1].decode("utf-8"),
                link_name=info[12].decode("utf-8"),
                kind=type_names.get(info[2], f"unknown({info[2]})"),
                lower=float(info[8]),
                upper=float(info[9]),
                max_force=float(info[10]),
                max_velocity=float(info[11]),
            )
        )
    return joints


def apply_contact_properties(pybullet, body_id: int, joints: Sequence[Joint]) -> None:
    """Mirror the Xacro's first-order rubber / FDM contact assumptions."""
    pybullet.changeDynamics(
        body_id, -1, lateralFriction=FDM_PLASTIC_LATERAL_FRICTION
    )
    for joint in joints:
        friction = (
            TIRE_LATERAL_FRICTION
            if joint.link_name.startswith("wheel_")
            else FDM_PLASTIC_LATERAL_FRICTION
        )
        pybullet.changeDynamics(
            body_id, joint.index, lateralFriction=friction
        )


def select_joints(joints: Sequence[Joint], names: Sequence[str]) -> list[Joint]:
    movable = [joint for joint in joints if joint.is_movable]
    if not names:
        return movable

    by_name = {joint.name: joint for joint in movable}
    unknown = [name for name in names if name not in by_name]
    if unknown:
        available = ", ".join(by_name)
        raise ValueError(
            f"Unknown or fixed joint(s): {', '.join(unknown)}. Movable: {available}"
        )
    return [by_name[name] for name in names]


def print_joint_table(joints: Sequence[Joint]) -> None:
    print(f"{'id':>3}  {'joint':<22} {'type':<11} {'range [rad]':<21} child link")
    print("-" * 86)
    for joint in joints:
        if joint.kind == "fixed":
            limits = "-"
        elif joint.is_continuous:
            limits = "continuous"
        else:
            limits = f"{joint.lower: .4f} .. {joint.upper: .4f}"
        print(
            f"{joint.index:>3}  {joint.name:<22} {joint.kind:<11} "
            f"{limits:<21} {joint.link_name}"
        )
    movable_count = sum(joint.is_movable for joint in joints)
    print(f"\nTotal: {len(joints)} joints ({movable_count} movable)")


def command_joint(pybullet, body_id: int, joint: Joint, target: float) -> None:
    force = joint.max_force if joint.max_force > 0.0 else 100.0
    if joint.is_continuous:
        pybullet.setJointMotorControl2(
            body_id,
            joint.index,
            pybullet.VELOCITY_CONTROL,
            targetVelocity=target,
            force=force,
        )
    else:
        kwargs = {
            "bodyUniqueId": body_id,
            "jointIndex": joint.index,
            "controlMode": pybullet.POSITION_CONTROL,
            "targetPosition": target,
            "force": force,
            "positionGain": 0.5,
            "velocityGain": 0.1,
        }
        if joint.max_velocity > 0.0:
            kwargs["maxVelocity"] = joint.max_velocity
        pybullet.setJointMotorControl2(**kwargs)


def fit_camera_to_body(pybullet, body_id: int) -> None:
    """Frame the complete model before native mouse camera control takes over."""
    bounds = [
        pybullet.getAABB(body_id, index)
        for index in range(pybullet.getNumJoints(body_id))
    ]
    minimum = [min(bound[0][axis] for bound in bounds) for axis in range(3)]
    maximum = [max(bound[1][axis] for bound in bounds) for axis in range(3)]
    target = [(minimum[axis] + maximum[axis]) * 0.5 for axis in range(3)]
    span = max(maximum[axis] - minimum[axis] for axis in range(3))
    pybullet.resetDebugVisualizerCamera(
        cameraDistance=max(1.0, span * 1.25),
        cameraYaw=110.0,
        cameraPitch=-25.0,
        cameraTargetPosition=target,
    )


def imu_samples_as_json(samples: Sequence[ImuSample], pretty: bool = False) -> str:
    payload = {
        "timestamp_s": samples[0].timestamp_s if samples else 0.0,
        "frame": {
            "gravity_world": "world",
            "gravity_imu": "each IMU's local xyz frame",
        },
        "imus": [sample.as_dict() for sample in samples],
    }
    return json.dumps(
        payload,
        ensure_ascii=False,
        indent=2 if pretty else None,
        separators=None if pretty else (",", ":"),
    )


class ImuMonitor:
    def __init__(
        self,
        imu_array: ModuleImuArray,
        visualizer: ImuVisualizer | None = None,
        print_rate_hz: float = 0.0,
    ) -> None:
        if print_rate_hz < 0.0:
            raise ValueError("--imu-print-rate must not be negative")
        self.imu_array = imu_array
        self.visualizer = visualizer
        self.print_rate_hz = print_rate_hz
        self.next_print_time_s = 0.0

    def update(self, timestamp_s: float) -> list[ImuSample]:
        samples = self.imu_array.sample(timestamp_s)
        if self.visualizer is not None:
            self.visualizer.update(samples)
        if (
            self.print_rate_hz > 0.0
            and timestamp_s + 1e-12 >= self.next_print_time_s
        ):
            print(imu_samples_as_json(samples))
            self.next_print_time_s += 1.0 / self.print_rate_hz
        return samples


def run_sliders(
    pybullet,
    body_id: int,
    joints: Sequence[Joint],
    imu_monitor: ImuMonitor,
) -> None:
    sliders: list[tuple[Joint, int]] = []
    for joint in joints:
        if joint.is_continuous:
            minimum, maximum, unit = -5.0, 5.0, "vel rad/s"
        else:
            minimum, maximum, unit = joint.lower, joint.upper, "pos rad"
            if minimum >= maximum:
                minimum, maximum = -math.pi, math.pi
        slider_id = pybullet.addUserDebugParameter(
            f"{joint.name} [{unit}]", minimum, maximum, 0.0
        )
        sliders.append((joint, slider_id))

    print("GUI sliders ready. Close the PyBullet window or press Ctrl+C to stop.")
    print(
        "Camera: Ctrl/Alt + left-drag=rotate, middle-drag=pan, "
        "right-drag=zoom, wheel=zoom"
    )
    simulation_time = 0.0
    imu_monitor.update(simulation_time)
    while pybullet.isConnected():
        for joint, slider_id in sliders:
            command_joint(
                pybullet,
                body_id,
                joint,
                pybullet.readUserDebugParameter(slider_id),
            )
        pybullet.stepSimulation()
        simulation_time += SIMULATION_TIMESTEP_S
        imu_monitor.update(simulation_time)
        time.sleep(SIMULATION_TIMESTEP_S)


def demo_target(joint: Joint, elapsed: float, order: int) -> float:
    phase = order * math.pi / 5.0
    if joint.is_continuous:
        return 3.0 * math.sin(2.0 * math.pi * 0.25 * elapsed + phase)
    amplitude = min(0.6, max(0.0, (joint.upper - joint.lower) * 0.35))
    center = (joint.lower + joint.upper) * 0.5
    return center + amplitude * math.sin(2.0 * math.pi * 0.25 * elapsed + phase)


def run_demo(
    pybullet,
    body_id: int,
    joints: Sequence[Joint],
    duration: float,
    gui: bool,
    imu_monitor: ImuMonitor,
) -> None:
    start = time.monotonic()
    print(f"Running sine-wave demo for {len(joints)} joint(s).")
    print(
        "Camera: Ctrl/Alt + left-drag=rotate, middle-drag=pan, "
        "right-drag=zoom, wheel=zoom"
    )
    while pybullet.isConnected():
        elapsed = time.monotonic() - start
        if duration > 0.0 and elapsed >= duration:
            break
        for order, joint in enumerate(joints):
            command_joint(pybullet, body_id, joint, demo_target(joint, elapsed, order))
        pybullet.stepSimulation()
        imu_monitor.update(elapsed)
        if gui:
            time.sleep(SIMULATION_TIMESTEP_S)


def run_check(
    pybullet,
    body_id: int,
    joints: Sequence[Joint],
    duration: float,
    imu_monitor: ImuMonitor,
) -> bool:
    if duration <= 0.0:
        raise ValueError("--duration must be greater than zero in check mode")

    initial = {
        joint.index: pybullet.getJointState(body_id, joint.index) for joint in joints
    }
    targets: dict[int, float] = {}
    for order, joint in enumerate(joints):
        sign = 1.0 if order % 2 == 0 else -1.0
        if joint.is_continuous:
            target = sign * 2.0
        else:
            target = min(joint.upper - 0.05, max(joint.lower + 0.05, sign * 0.35))
        targets[joint.index] = target
        command_joint(pybullet, body_id, joint, target)

    steps = max(1, math.ceil(duration * 240.0))
    for step in range(steps):
        pybullet.stepSimulation()
        imu_monitor.update((step + 1) * SIMULATION_TIMESTEP_S)

    print(f"{'joint':<22} {'command':>10} {'measured':>10} {'response':>10} result")
    print("-" * 70)
    all_passed = True
    for joint in joints:
        final_state = pybullet.getJointState(body_id, joint.index)
        if joint.is_continuous:
            measured = float(final_state[1])
            response = abs(measured)
            passed = response >= 0.1 and measured * targets[joint.index] > 0.0
        else:
            measured = float(final_state[0])
            response = abs(measured - float(initial[joint.index][0]))
            passed = response >= 0.03
        all_passed &= passed
        print(
            f"{joint.name:<22} {targets[joint.index]:>10.4f} "
            f"{measured:>10.4f} {response:>10.4f} "
            f"{'PASS' if passed else 'FAIL'}"
        )
    print(f"\nJoint motion check: {'PASS' if all_passed else 'FAIL'}")
    return all_passed


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Load a URDF/Xacro into PyBullet and verify joint motion."
    )
    parser.add_argument(
        "--model",
        type=Path,
        default=DEFAULT_MODEL,
        help=f"URDF or Xacro path (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--mode",
        choices=("sliders", "demo", "check", "list", "imu"),
        default="sliders",
        help="sliders/demo open GUI; check/list/imu run without GUI",
    )
    parser.add_argument(
        "--joint",
        action="append",
        default=[],
        metavar="NAME",
        help="operate only this movable joint (repeatable)",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=2.0,
        help="demo/check duration in seconds; 0 makes demo run until closed",
    )
    parser.add_argument(
        "--floating-base",
        action="store_true",
        help="do not fix base_link to the world",
    )
    parser.add_argument(
        "--ignore-gravity",
        action="store_true",
        help="disable gravity to isolate joint actuation from load capacity",
    )
    parser.add_argument(
        "--export-urdf",
        type=Path,
        help="also save the expanded, resource-resolved URDF here",
    )
    parser.add_argument(
        "--imu-link",
        action="append",
        default=[],
        metavar="LINK",
        help="mount IMUs on these links instead of the six default modules",
    )
    parser.add_argument(
        "--imu-print-rate",
        type=float,
        default=0.0,
        metavar="HZ",
        help="print compact IMU JSON at this rate during sliders/demo/check",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_argument_parser().parse_args(argv)
    pybullet = import_pybullet()
    gui = args.mode in {"sliders", "demo"}
    connection = pybullet.connect(pybullet.GUI if gui else pybullet.DIRECT)
    if connection < 0:
        raise RuntimeError("Could not connect to PyBullet")

    try:
        pybullet.setTimeStep(SIMULATION_TIMESTEP_S)
        pybullet.setGravity(
            *((0.0, 0.0, 0.0) if args.ignore_gravity else GRAVITY_WORLD_M_S2)
        )

        with prepared_urdf(args.model) as urdf_path:
            if args.export_urdf:
                destination = args.export_urdf.expanduser().resolve()
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(urdf_path, destination)
                print(f"Expanded URDF: {destination}")

            try:
                body_id = pybullet.loadURDF(
                    str(urdf_path),
                    basePosition=[0.0, 0.0, 0.35],
                    useFixedBase=not args.floating_base,
                    flags=pybullet.URDF_USE_INERTIA_FROM_FILE,
                )
            except pybullet.error as exc:
                raise RuntimeError(
                    f"PyBullet failed to load '{args.model}': {exc}"
                ) from exc
            if body_id < 0:
                raise RuntimeError(f"PyBullet failed to load {args.model}")
            joints = read_joints(pybullet, body_id)
            apply_contact_properties(pybullet, body_id, joints)

            if args.mode == "list":
                print_joint_table(joints)
                return 0

            imu_links = args.imu_link if args.imu_link else MODULE_LINK_NAMES
            imu_array = ModuleImuArray(pybullet, body_id, imu_links)
            visualizer = ImuVisualizer(pybullet, imu_array) if gui else None
            imu_monitor = ImuMonitor(
                imu_array,
                visualizer=visualizer,
                print_rate_hz=args.imu_print_rate,
            )
            initial_imu_samples = imu_monitor.update(0.0)
            if args.mode == "imu":
                print(imu_samples_as_json(initial_imu_samples, pretty=True))
                return 0

            if gui:
                fit_camera_to_body(pybullet, body_id)
                print(
                    "Module IMUs: "
                    + ", ".join(imu.name for imu in imu_array.imus)
                )

            selected = select_joints(joints, args.joint)
            if not selected:
                raise RuntimeError("The model has no movable joints")
            if args.mode == "sliders":
                run_sliders(pybullet, body_id, selected, imu_monitor)
            elif args.mode == "demo":
                run_demo(
                    pybullet,
                    body_id,
                    selected,
                    args.duration,
                    gui=True,
                    imu_monitor=imu_monitor,
                )
            elif args.mode == "check":
                return 0 if run_check(
                    pybullet, body_id, selected, args.duration, imu_monitor
                ) else 1
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        if pybullet.isConnected():
            pybullet.disconnect()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (FileNotFoundError, RuntimeError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(2) from error
