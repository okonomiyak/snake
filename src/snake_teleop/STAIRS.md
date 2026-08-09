# 中央階段の昇降

`snake_controller` には、競技フィールド中央の細い階段に合わせた昇降モードが
あります。STLから読み取った蹴上げ形状を滑らかな姿勢曲線にし、その曲げを
先頭から尾部へ送る shift control です。

## シミュレーションでの配置

上りは、先頭モジュール `base_end_1` を最下段へ向けます。次の配置値は中央
レーン（world Yがおよそ `0.22 m`）へ合わせるための初期値です。

```bash
ros2 launch snake_bringup snake_bringup.launch.py \
  spawn_x:=-1.55 spawn_y:=0.17 spawn_z:=0.15 spawn_yaw:=0.0
```

下りは機体を反転し、先頭モジュールを最上段の縁へ向けます。

```bash
ros2 launch snake_bringup snake_bringup.launch.py \
  spawn_x:=2.88 spawn_y:=0.27 spawn_z:=1.50 spawn_yaw:=3.14159
```

STLの三角形メッシュと接触判定には誤差があるため、開始前に手動操作で先頭輪を
最初の蹴上げから約 `0.05–0.10 m` 手前へ合わせてください。steerは全て
`0 rad`にします。

## 開始と停止

DualSenseでは十字キー上が上り、十字キー下が下り、`△`が即時中断です。
端末からも操作できます。

```bash
ros2 service call /snake/stairs/up std_srvs/srv/Trigger '{}'
ros2 service call /snake/stairs/down std_srvs/srv/Trigger '{}'
ros2 service call /snake/stairs/status std_srvs/srv/Trigger '{}'
ros2 service call /snake/stairs/cancel std_srvs/srv/Trigger '{}'
```

中断、関節到達失敗、または45秒のタイムアウト時は、全wheelを直ちに
`0 rad/s`にし、liftはその時点の角度を保持します。fault後は `cancel` を実行して
から再開します。

## 制御の流れ

1. 現在のlift角から階段進入姿勢へ、角速度制限付きで変形する。
2. 6モジュール位置で階段曲線の接線角を求め、隣接する接線角の差を5個のliftへ
   指令する。
3. 左右12輪のencoder増分の中央値から進行距離を求め、姿勢曲線を尾部方向へ
   シフトする。
4. lift追従誤差が既定の `0.30 rad`を超えた間は走行を一時停止する。
5. 尾部が階段を抜けたらwheelを停止し、全liftを `0 rad`へ戻す。

encoderを取得できない場合だけ、wheel指令、半径、効率係数から進行距離を推定
します。主要な調整値は `stair_wheel_speed`、`stair_drive_efficiency`、
`stair_riser_blend`、`stair_max_lift_rate` です。

通常は `controller_lift:=true`（既定値）で起動します。GUIでliftを直接確認する
場合だけ `controller_lift:=false` にすると、controllerからGUI bridgeへlift topic
の所有権が切り替わります。この状態では階段serviceは開始しません。

## 実機で調整する前に

現在のURDFには駆動輪モータの最大トルク、減速比、最高回転数が入っていません。
また、摩擦係数は初期推定値です。最初は機体を支持できる治具と非常停止を用意し、
`stair_wheel_speed`を低くして、実測したwheel半径・摩擦・電流制限を反映して
ください。liftの堵転トルクを連続使用可能なトルクとして扱わないでください。
