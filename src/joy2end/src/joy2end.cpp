#include <iterator>
#define _USER_MATH_DEFINES
#include <chrono>
#include <cmath>
#include <memory>
#include <string>
#include <vector>

#include "geometry_msgs/msg/transform_stamped.hpp"
#include "rclcpp/rclcpp.hpp"
#include "sensor_msgs/msg/joy.hpp"
#include "std_msgs/msg/string.hpp"
#include "tf2_ros/transform_broadcaster.h"

#include <Eigen/Dense>

using namespace std::chrono_literals;

// Joy Subscriber
class Joy2End : public rclcpp::Node {
public:
  Joy2End() : Node("joy2end") {
    tf_broadcaster_ = std::make_unique<tf2_ros::TransformBroadcaster>(*this);
    auto joy_callback = [this](sensor_msgs::msg::Joy::UniquePtr msg) -> void {
      /*std::stringstream ss;
      for (auto a : msg->axes)
        ss << a << " ";
      RCLCPP_INFO(this->get_logger(), "Axes: %s", ss.str().c_str());*/

      float Lstick_y = msg->axes[0];
      float Lstick_x = msg->axes[1];
      float Rstick_x = msg->axes[3];
      float Rstick_y = msg->axes[4];

      float RIGHTandLEFT = msg->axes[6];
      float UPandDOWN = msg->axes[7];

      float L = msg->buttons[4];
      float R = msg->buttons[5];

      double dx = Lstick_x / 1000.0;
      double dy = Lstick_y / 1000.0;
      double dz = Rstick_y / 1000.0;
      Eigen::Vector3d displacement(dx, dy, dz);

      double input_yaw = L / 50.0 + R / -50.0;
      double input_roll = RIGHTandLEFT / -50.0;
      double input_pitch = UPandDOWN / 50.0;

      Eigen::Vector3d axis_x = q * Eigen::Vector3d::UnitX();
      Eigen::Vector3d axis_y = q * Eigen::Vector3d::UnitY();
      Eigen::Vector3d axis_z = q * Eigen::Vector3d::UnitZ();

      Eigen::Quaterniond dq = Eigen::AngleAxisd(input_yaw, axis_z) * Eigen::AngleAxisd(input_pitch, axis_y) * Eigen::AngleAxisd(input_roll, axis_x);
      q = dq * q;
      q.normalize();
      displacement = q * displacement;
      pos += displacement;

      rclcpp::Time now = this->now();
      geometry_msgs::msg::TransformStamped t;
      t.header.stamp = now;
      t.header.frame_id = "base_link";
      t.child_frame_id = "target_endeffector";

      t.transform.translation.x = pos.x();
      t.transform.translation.y = pos.y();
      t.transform.translation.z = pos.z();
      t.transform.rotation.x = q.x();
      t.transform.rotation.y = q.y();
      t.transform.rotation.z = q.z();
      t.transform.rotation.w = q.w();

      tf_broadcaster_->sendTransform(t);
    };

    subscription_ = this->create_subscription<sensor_msgs::msg::Joy>(
        "/joy", 10, joy_callback);
  }

private:
  std::unique_ptr<tf2_ros::TransformBroadcaster> tf_broadcaster_;
  rclcpp::Subscription<sensor_msgs::msg::Joy>::SharedPtr subscription_;
  Eigen::Vector3d pos = Eigen::Vector3d::Zero();
  Eigen::Quaterniond q = Eigen::Quaterniond::Identity();
};

int main(int argc, char *argv[]) {
  rclcpp::init(argc, argv);
  rclcpp::spin(std::make_shared<Joy2End>());
  rclcpp::shutdown();
  return 0;
}
