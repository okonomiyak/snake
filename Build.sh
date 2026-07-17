clear
pkill ros2
pkill gz sim server
pkill gz sim gui
colcon build
source install/setup.bash
ros2 launch snake_bringup snake_bringup.launch.py
