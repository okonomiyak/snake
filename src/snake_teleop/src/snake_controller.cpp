#include <algorithm>
#include <chrono>
#include <cmath>
#include <map>
#include <memory>
#include <string>
#include <vector>

#include <Eigen/Dense>
#include <geometry_msgs/msg/transform_stamped.hpp>
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/joy.hpp>
#include <std_msgs/msg/float64.hpp>
#include <tf2/LinearMath/Matrix3x3.h>
#include <tf2/LinearMath/Quaternion.h>
#include <tf2/utils.h>
#include <tf2_eigen/tf2_eigen.hpp>
#include <tf2_ros/buffer.h>
#include <tf2_ros/transform_broadcaster.h>
#include <tf2_ros/transform_listener.h>

using namespace std::chrono_literals;

struct JointConfig {
  std::string name;
  Eigen::Vector3d pos;
  double yaw;
};

class SnakeController : public rclcpp::Node {
public:
  SnakeController()
      : Node("snake_controller"), initialized_(false), target_yaw_(0.0),
        first_run_(true) {
    // --- 1. TF初期化 ---
    tf_buffer_ = std::make_shared<tf2_ros::Buffer>(this->get_clock());
    tf_listener_ = std::make_shared<tf2_ros::TransformListener>(*tf_buffer_);
    tf_broadcaster_ = std::make_unique<tf2_ros::TransformBroadcaster>(*this);

    // --- 2. Joy購読 ---
    joy_sub_ = this->create_subscription<sensor_msgs::msg::Joy>(
        "/joy", 10, [this](const sensor_msgs::msg::Joy::SharedPtr msg) {
          // Lスティック左右 (旋回)
          l_stick_y_ = msg->axes[0];

          // --- L2 / R2 トリガーの処理 ---
          // ⚠️ ROS
          // 2のjoyノードは、起動直後(触る前)にトリガー値を「0.0」として送ってきます。
          // 一度でも触ると「離した状態＝1.0、完全に引いた状態＝-1.0」になります。
          // 起動直後にロボットが勝手に半分の速度で走り出すのを防ぐためのフラグ処理です。
          if (msg->axes[2] != 0.0 && msg->axes[2] != 1.0)
            l2_touched_ = true;
          if (msg->axes[5] != 0.0 && msg->axes[5] != 1.0)
            r2_touched_ = true;

          // 離しているとき(1.0) -> 0.0、引いているとき(-1.0) -> 1.0 に変換
          double l2_val = l2_touched_ ? (1.0 - msg->axes[2]) / 2.0 : 0.0;
          double r2_val = r2_touched_ ? (1.0 - msg->axes[5]) / 2.0 : 0.0;

          // R2で前進、L2で後退 (最大速度 15.0)
          current_speed_ = (r2_val - l2_val) * 15.0;

          // --- R1 / L1 で選択関節を切り替え ---
          if (msg->buttons[5] == 1 && r1_ready_) { // R1
            target_lift_idx_ = std::min(target_lift_idx_ + 1, 4);
            r1_ready_ = false;
            RCLCPP_INFO(this->get_logger(), "Selected Lift: %d",
                        target_lift_idx_);
          } else if (msg->buttons[5] == 0) {
            r1_ready_ = true;
          }

          if (msg->buttons[4] == 1 && l1_ready_) { // L1
            target_lift_idx_ = std::max(target_lift_idx_ - 1, 0);
            l1_ready_ = false;
            RCLCPP_INFO(this->get_logger(), "Selected Lift: %d",
                        target_lift_idx_);
          } else if (msg->buttons[4] == 0) {
            l1_ready_ = true;
          }

          // --- 右スティック上下で値を変化 (axes[4] または 3,
          // コントローラによる) ---
          // スティックを倒している間、少しずつ角度を変える
          double r_stick_v = msg->axes[4];
          lift_angles_[target_lift_idx_] +=
              r_stick_v * 0.05; // 感度はここで調整
          lift_angles_[target_lift_idx_] =
              std::clamp(lift_angles_[target_lift_idx_], -1.0, 1.0);

          // --- B. 〇ボタンで上昇 (ボタンインデックス 1) ---
          if (msg->buttons[1] == 1 && circle_ready_) {
            lift_angles_[target_lift_idx_] += STEP_ANGLE;
            circle_ready_ = false; // 離すまで次を判定しない
            RCLCPP_INFO(this->get_logger(), "Lift[%d] UP: %.2f",
                        target_lift_idx_, lift_angles_[target_lift_idx_]);
          } else if (msg->buttons[1] == 0) {
            circle_ready_ = true;
          }

          // --- C. ×ボタンで下降 (ボタンインデックス 0) ---
          if (msg->buttons[0] == 1 && cross_ready_) {
            lift_angles_[target_lift_idx_] -= STEP_ANGLE;
            cross_ready_ = false;
            RCLCPP_INFO(this->get_logger(), "Lift[%d] DOWN: %.2f",
                        target_lift_idx_, lift_angles_[target_lift_idx_]);
          } else if (msg->buttons[0] == 0) {
            cross_ready_ = true;
          }

          // 角度リミッター (物理的な限界を超えないように)
          lift_angles_[target_lift_idx_] =
              std::clamp(lift_angles_[target_lift_idx_], -1.2, 1.2);
          // --- □ボタン：押している間は強制フラット (ボタンインデックス 3) ---
          if (msg->buttons[3] == 1) {
            // 全リフトを 0.0 に固定
            lift_angles_.assign(5, 0.0);

            // 伸縮カメラも一番下へ強制
            //tail_cam_height_ = 0.0;

            // ステア（左右）も制御しているならここに追加
            // steer_angles_.assign(5, 0.0);

            // デバッグログ（出しすぎると重いので必要に応じて）
            // RCLCPP_DEBUG(this->get_logger(), "Forcing Full Flat...");
          }
        });
    // コンストラクタ内に追加
    lift_angles_.assign(5, 0.0); // 最初は全部 0.0（水平）

    // --- 3. ジョイント・フレーム定義 ---
    steer_joints_ = {"steer_base", "steer1", "steer2", "steer3", "steer4"};
    lift_joints_ = {"lift_base", "lift1", "lift2", "lift3", "lift4"};
    wheel_joints_ = {"wheel_left_base", "wheel_right_base", "wheel_left1",
                     "wheel_right1",    "wheel_left2",      "wheel_right2",
                     "wheel_left3",     "wheel_right3",     "wheel_left4",
                     "wheel_right4",    "wheel_left_end",   "wheel_right_end"};
    target_frames_ = {"sim/arm-yaw_start_1", "sim/arm-yaw1_1",
                      "sim/arm-yaw2_1",      "sim/arm-yaw3_1",
                      "sim/arm-yaw4_1",      "sim/base_end_1"};

    // --- 4. パブリッシャー生成 ---
    auto create_pubs = [this](const std::vector<std::string> &j,
                              std::string type) {
      for (const auto &n : j)
        pubs_[n] = this->create_publisher<std_msgs::msg::Float64>(
            "/model/snake/joint/" + n + "/" + type, 10);
    };
    create_pubs(steer_joints_, "cmd_pos");
    create_pubs(lift_joints_, "cmd_pos");
    create_pubs(wheel_joints_, "cmd_vel");

    timer_ = this->create_wall_timer(
        33ms, std::bind(&SnakeController::timer_callback, this));
    initialized_ = true;
  }

private:
  // ==========================================
  // 核心ロジック：IK計算
  // ==========================================
  std::vector<JointConfig> calc_ik() {
    std::vector<JointConfig> joints;

    // ==========================================
    // 1. TFから現在の座標と「Yaw」を正確に取得
    // ==========================================
    for (const auto &frame : target_frames_) {
      try {
        auto t = tf_buffer_->lookupTransform("world", frame, rclcpp::Time(0));
        JointConfig j;
        j.name = frame;
        j.pos << t.transform.translation.x, t.transform.translation.y, 0.0;

        // ✅ 以前のようにちゃんとYawを取る
        tf2::Quaternion q(t.transform.rotation.x, t.transform.rotation.y,
                          t.transform.rotation.z, t.transform.rotation.w);
        double r, p, y;
        tf2::Matrix3x3(q).getRPY(r, p, y);
        j.yaw = y;

        joints.push_back(j);
      } catch (...) {
        return {};
      }
    }

    if (joints.size() < 6)
      return {};

    // パラメータ (p5.jsから移植)
    const double L = 0.115;
    const double RADIUS = 0.04;
    const double ANGLE_LIMIT = 1.5708;

    // ターゲット算出（お尻基準）
    double base_offset_x = 0.6;
    double target_y = l_stick_y_ * 1;
    double ref_yaw = joints[5].yaw;

    Eigen::Vector3d target_pos;
    target_pos.x() = joints[5].pos.x() + std::cos(ref_yaw) * base_offset_x -
                     std::sin(ref_yaw) * target_y;
    target_pos.y() = joints[5].pos.y() + std::sin(ref_yaw) * base_offset_x +
                     std::cos(ref_yaw) * target_y;
    target_pos.z() = 0.0;

    // ==========================================
    // 2. p5.jsの座標計算ロジック (Posの更新)
    // ==========================================
    joints[0].pos = target_pos;

    for (size_t i = 1; i < joints.size(); ++i) {
      Eigen::Vector3d dir = joints[i].pos - joints[i - 1].pos;
      double currentAngle = std::atan2(dir.y(), dir.x());

      if (i > 1) {
        Eigen::Vector3d prevDir = joints[i - 1].pos - joints[i - 2].pos;
        double prevAngle = std::atan2(prevDir.y(), prevDir.x());

        double diff = currentAngle - prevAngle;
        while (diff > M_PI)
          diff -= 2.0 * M_PI;
        while (diff < -M_PI)
          diff += 2.0 * M_PI;

        diff = std::clamp(diff, -ANGLE_LIMIT, ANGLE_LIMIT);
        currentAngle = prevAngle + diff;
      }

      Eigen::Vector3d candidatePos;
      candidatePos.x() = joints[i - 1].pos.x() + std::cos(currentAngle) * L;
      candidatePos.y() = joints[i - 1].pos.y() + std::sin(currentAngle) * L;
      candidatePos.z() = 0.0;

      // 自己衝突回避 (押し出し)
      for (int j = i - 2; j >= 0; --j) {
        Eigen::Vector3d other = joints[j].pos;
        double d = (candidatePos - other).norm();
        double minSafe = RADIUS * 2.0;

        if (d < minSafe) {
          Eigen::Vector3d pushDir = (candidatePos - other).normalized();
          if (pushDir.norm() == 0)
            pushDir = Eigen::Vector3d(1, 0, 0);

          candidatePos = other + pushDir * minSafe;
          Eigen::Vector3d finalDir =
              (candidatePos - joints[i - 1].pos).normalized();
          candidatePos = joints[i - 1].pos + finalDir * L;
        }
      }
      joints[i].pos = candidatePos;
    }

    // ==========================================
    // 3. ✅【超重要】新座標から Yaw を再計算する！
    // ==========================================
    // p5.jsで決まった新しい点と点の位置関係から、各節の向いている絶対角度(Yaw)を求める
    // 頭側(i) と 尻尾側(i+1) を結ぶベクトルが、その節の向きになる
    for (size_t i = 0; i < joints.size() - 1; ++i) {
      Eigen::Vector3d dir_forward = joints[i].pos - joints[i + 1].pos;
      joints[i].yaw = std::atan2(dir_forward.y(), dir_forward.x());
    }
    // 最後の尻尾の向きは、1つ前の節と同じにしておく
    joints[5].yaw = joints[4].yaw;

    // Yawまで完璧に計算された JointConfig の配列を返す
    return joints;
  }

  void timer_callback() {
    if (!initialized_)
      return;
    auto joints = calc_ik();
    if (joints.empty())
      return;
    // ステア(うねうね)配信
    for (size_t i = 0; i < steer_joints_.size(); ++i) {
      // ✅ 修正：絶対に「絶対角(joints[0].yaw)」をそのまま入れない！
      // 前の節と今の節の「角度の差（相対角）」だけをモーターに送る
      double cmd = joints[i + 1].yaw - joints[i].yaw;

      // 角度の正規化 (-PI ~ PI)
      while (cmd > M_PI)
        cmd -= 2.0 * M_PI;
      while (cmd < -M_PI)
        cmd += 2.0 * M_PI;

      auto msg = std_msgs::msg::Float64();

      // ✅ 先ほどの「左右反転直すためのマイナス」もそのまま適用
      msg.data = std::clamp(cmd, -1.5708, 1.5708);

      pubs_[steer_joints_[i]]->publish(msg);
    }

    // リフト(固定)
    /*for (const auto &n : lift_joints_) {
      auto msg = std_msgs::msg::Float64();
      msg.data = 1.5708 / 2;
      pubs_[n]->publish(msg);
    }*/

    for (size_t i = 0; i < lift_joints_.size(); ++i) {
      auto msg = std_msgs::msg::Float64();
      msg.data = lift_angles_[i];
      pubs_[lift_joints_[i]]->publish(msg);
    }

    // タイヤ(駆動)
    // L2/R2トリガーで計算された速度をそのまま代入
    double speed = current_speed_;

    for (const auto &n : wheel_joints_) {
      auto msg = std_msgs::msg::Float64();
      msg.data = (n.find("right") != std::string::npos) ? -speed : speed;
      pubs_[n]->publish(msg);
    }
  }

  // メンバ変数
  bool initialized_, first_run_;
  double l_stick_x_ = 0.0;
  std::shared_ptr<tf2_ros::Buffer> tf_buffer_;
  std::shared_ptr<tf2_ros::TransformListener> tf_listener_;
  std::unique_ptr<tf2_ros::TransformBroadcaster> tf_broadcaster_;
  std::vector<std::string> steer_joints_, lift_joints_, wheel_joints_,
      target_frames_;
  std::map<std::string, rclcpp::Publisher<std_msgs::msg::Float64>::SharedPtr>
      pubs_;
  rclcpp::Subscription<sensor_msgs::msg::Joy>::SharedPtr joy_sub_;
  rclcpp::TimerBase::SharedPtr timer_;
  double target_yaw_ = 0.0;
  double l_stick_y_ = 0.0;
  double current_speed_ = 0.0;
  bool l2_touched_ = false;
  bool r2_touched_ = false;
  // クラスの下の方に追加
  int target_lift_idx_ = 0;         // 現在選択中の Lift 関節 (0~4)
  std::vector<double> lift_angles_; // 各 Lift 関節の現在の角度（5個分）
  bool l1_ready_ = true;            // ボタン押しっぱなし防止用
  bool r1_ready_ = true;
  // メンバ変数エリアに追加
  bool circle_ready_ = true;
  bool cross_ready_ = true;
  const double STEP_ANGLE = 0.087; // 1回押すごとに動く角度 (約5度)
};

int main(int argc, char **argv) {
  rclcpp::init(argc, argv);
  rclcpp::spin(std::make_shared<SnakeController>());
  rclcpp::shutdown();
  return 0;
}
