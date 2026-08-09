#include "snake_teleop/stair_gait.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <optional>
#include <string>

namespace
{

using snake_teleop::kLiftJointCount;
using snake_teleop::StairCommand;
using snake_teleop::StairDirection;
using snake_teleop::StairGait;
using snake_teleop::StairGaitParameters;
using snake_teleop::StairPhase;

void require(bool condition, const std::string & message)
{
  if (!condition) {
    std::cerr << "FAIL: " << message << '\n';
    std::exit(1);
  }
}

double maximum_absolute(const std::array<double, kLiftJointCount> & values)
{
  double result = 0.0;
  for (double value : values) {
    result = std::max(result, std::abs(value));
  }
  return result;
}

void test_profiles_are_bounded_and_directional()
{
  StairGait gait;
  const auto up = gait.profile(0.0, StairDirection::Up);
  const auto down = gait.profile(0.0, StairDirection::Down);

  require(up.back() < 0.0,
          "up profile must raise the head with a negative final lift");
  require(down.back() > 0.0,
          "down profile must lower the head with a positive final lift");
  require(maximum_absolute(up) <= gait.parameters().max_lift_angle_rad + 1e-12,
          "up profile exceeded the lift limit");
  require(maximum_absolute(down) <=
              gait.parameters().max_lift_angle_rad + 1e-12,
          "down profile exceeded the lift limit");
}

void test_prepare_traverse_level_complete()
{
  StairGaitParameters parameters;
  parameters.max_lift_rate_rad_s = 10.0;
  parameters.prepare_duration_s = 0.1;
  parameters.prepare_timeout_s = 0.5;
  parameters.level_duration_s = 0.1;
  parameters.level_timeout_s = 0.5;
  parameters.sequence_timeout_s = 10.0;
  StairGait gait(parameters);

  std::string error;
  require(gait.start(StairDirection::Up, {}, &error),
          "could not start ascent: " + error);
  StairCommand command;
  for (int i = 0; i < 5 && gait.phase() == StairPhase::Prepare; ++i) {
    command = gait.update(0.1, std::nullopt, command.lift_positions_rad);
  }
  require(gait.phase() == StairPhase::Traverse,
          "prepare phase did not enter traverse");

  while (gait.phase() == StairPhase::Traverse) {
    const auto measured = gait.profile(gait.progress_m(), StairDirection::Up);
    command = gait.update(0.05, 0.25, measured);
  }
  require(gait.phase() == StairPhase::Level,
          "traverse phase did not enter level");
  require(command.wheel_speed_rad_s == 0.0,
          "wheels were not stopped on entry to level");

  const std::array<double, kLiftJointCount> level{};
  for (int i = 0; i < 5 && gait.phase() == StairPhase::Level; ++i) {
    command = gait.update(0.1, 0.0, level);
  }
  require(gait.phase() == StairPhase::Complete, "level phase did not complete");
  require(maximum_absolute(command.lift_positions_rad) < 1e-12,
          "completed gait did not command a level body");
}

void test_joint_error_pauses_drive()
{
  StairGaitParameters parameters;
  parameters.max_lift_rate_rad_s = 10.0;
  parameters.prepare_duration_s = 0.0;
  parameters.prepare_timeout_s = 0.5;
  StairGait gait(parameters);
  const auto entry = gait.profile(0.0, StairDirection::Up);
  require(gait.start(StairDirection::Up, entry), "could not start gait");
  gait.update(0.1, 0.0, entry);
  require(gait.phase() == StairPhase::Traverse, "gait did not leave prepare");

  std::array<double, kLiftJointCount> wrong{};
  wrong.fill(1.2);
  const double before = gait.progress_m();
  const auto command = gait.update(0.1, 0.2, wrong);
  require(command.wheel_speed_rad_s == 0.0,
          "joint tracking error did not pause the wheels");
  require(std::abs(gait.progress_m() - before) < 1e-12,
          "progress advanced while the joints were not ready");
}

void test_stall_times_out_and_cancel_recovers()
{
  StairGaitParameters parameters;
  parameters.max_lift_rate_rad_s = 10.0;
  parameters.prepare_duration_s = 0.0;
  parameters.prepare_timeout_s = 0.2;
  parameters.sequence_timeout_s = 0.35;
  StairGait gait(parameters);
  const auto entry = gait.profile(0.0, StairDirection::Up);
  require(gait.start(StairDirection::Up, entry), "could not start gait");
  gait.update(0.1, 0.0, entry);
  for (int i = 0; i < 5 && !gait.has_fault(); ++i) {
    gait.update(0.1, 0.0, entry);
  }
  require(gait.has_fault(), "stalled gait did not time out");
  require(gait.blocks_manual_control(),
          "fault did not block accidental manual takeover");

  gait.cancel(entry);
  require(gait.phase() == StairPhase::Idle, "cancel did not clear the fault");
  require(!gait.blocks_manual_control(),
          "cancel did not restore manual control");
}

void test_slew_rate_is_limited()
{
  StairGaitParameters parameters;
  parameters.max_lift_rate_rad_s = 0.2;
  parameters.prepare_duration_s = 1.0;
  parameters.prepare_timeout_s = 5.0;
  StairGait gait(parameters);
  require(gait.start(StairDirection::Down, {}), "could not start descent");
  const auto command = gait.update(0.1, std::nullopt);
  require(maximum_absolute(command.lift_positions_rad) <= 0.0200001,
          "lift target exceeded the configured slew rate");
}

} // namespace

int main()
{
  test_profiles_are_bounded_and_directional();
  test_prepare_traverse_level_complete();
  test_joint_error_pauses_drive();
  test_stall_times_out_and_cancel_recovers();
  test_slew_rate_is_limited();
  std::cout << "stair gait tests: PASS\n";
  return 0;
}
