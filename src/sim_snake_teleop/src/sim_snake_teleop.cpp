#include <memory>
#include <string>
#include <map>
#include "rclcpp/rclcpp.hpp"
#include "sensor_msgs/msg/joint_state.hpp"
#include "std_msgs/msg/float64.hpp"

class SnakeBridge : public rclcpp::Node {
public:
  SnakeBridge() : Node("snake_bridge") {
    sub_ = this->create_subscription<sensor_msgs::msg::JointState>(
      "/joint_states_ideal", 10, std::bind(&SnakeBridge::callback, this, std::placeholders::_1));
  }
private:
  std::map<std::string, rclcpp::Publisher<std_msgs::msg::Float64>::SharedPtr> pubs_;
  rclcpp::Subscription<sensor_msgs::msg::JointState>::SharedPtr sub_;

  void callback(const sensor_msgs::msg::JointState::SharedPtr msg) {
    for (size_t i = 0; i < msg->name.size(); ++i) {
      if (i >= msg->position.size()) {
        continue;
      }
      const std::string &n = msg->name[i];
      // snake_controllerと競合させず、GUIからはliftだけを処理する。
      if (n.rfind("lift", 0) == 0) {
        if (pubs_.find(n) == pubs_.end()) {
          pubs_[n] = this->create_publisher<std_msgs::msg::Float64>("/model/snake/joint/" + n + "/cmd_pos", 10);
        }
        auto out = std_msgs::msg::Float64();
        out.data = msg->position[i];
        pubs_[n]->publish(out);
      }
    }
  }
};

int main(int argc, char **argv) {
  rclcpp::init(argc, argv);
  rclcpp::spin(std::make_shared<SnakeBridge>());
  rclcpp::shutdown();
  return 0;
}
