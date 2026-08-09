# URDF/Xacro ジョイント動作検証

`snake_description` のXacroをPythonで展開し、PyBullet上でジョイントを操作するための最小環境です。ROS 2やGazeboを起動しなくても動作します。

## セットアップ

リポジトリのルートで次を実行します。

```bash
python3 -m venv algorithm_test/.venv --system-site-packages
algorithm_test/.venv/bin/python -m pip install -r algorithm_test/requirements.txt
```

Dockerコンテナ内でも同じコマンドを使用できます。GUI表示には、コンテナ起動時にリポジトリ既存のX11設定が必要です。

## 実行

GUIスライダーで操作します。`lift*` / `steer*` は位置 `[rad]`、`wheel*` は速度 `[rad/s]` の指令です。

```bash
algorithm_test/.venv/bin/python algorithm_test/urdf_joint_viewer.py
```

起動時に機体全体へ視点が自動調整されます。3Dビュー上で次のマウス操作ができます。

- `Ctrl` または `Alt` + 左ドラッグ: 回転
- `Ctrl` または `Alt` + 中ドラッグ: パン移動
- `Ctrl` または `Alt` + 右ドラッグ、またはホイール: ズーム

各モジュール上面の中央にはオレンジ色の仮想IMUを配置します。赤線はワールド座標での重力方向、ラベルの `g_imu=[x, y, z]` は同じ重力ベクトルを各IMU座標へ変換した値 `[m/s²]` です。対象は `imu_start`, `imu_1`〜`imu_4`, `imu_end` の6個です。

全可動ジョイントへ指令を出し、数値で応答を確認します。このモードはGUI不要で、成功時の終了コードは `0` です。実機相当トルクで純粋に可動だけを確認する場合は、床のない空中片持ち荷重を除外するため `--ignore-gravity` を付けます。

```bash
algorithm_test/.venv/bin/python algorithm_test/urdf_joint_viewer.py \
  --mode check --ignore-gravity
```

`--ignore-gravity`を外すと、先頭モジュールだけを空中固定して残りを支持しない厳しい荷重試験になります。実機寄せした現在のモデルでは全軸同時テストがFAILしても異常とは限りません。階段上りの判定には、床・階段との接触を含む別の試験を使います。

そのほかの例です。

```bash
# ジョイント一覧（固定ジョイントを含む）
algorithm_test/.venv/bin/python algorithm_test/urdf_joint_viewer.py --mode list

# 2秒間のサイン波デモ
algorithm_test/.venv/bin/python algorithm_test/urdf_joint_viewer.py --mode demo --duration 2

# 現在の6個のIMU値をJSONで取得（GUI不要）
algorithm_test/.venv/bin/python algorithm_test/urdf_joint_viewer.py --mode imu

# GUI動作中のIMU値を10 HzのJSON Linesで標準出力
algorithm_test/.venv/bin/python algorithm_test/urdf_joint_viewer.py --imu-print-rate 10

# lift_base だけを動作確認
algorithm_test/.venv/bin/python algorithm_test/urdf_joint_viewer.py --mode check --joint lift_base

# Xacro展開後のURDFも保存
algorithm_test/.venv/bin/python algorithm_test/urdf_joint_viewer.py --mode list \
  --export-urdf /tmp/snake_pybullet.urdf
```

制御プログラムからは `ModuleImuArray.sample()` を直接呼び出せます。

```python
from algorithm_test.module_imu import ModuleImuArray

# pybulletへロード済みのbody_idを渡す
imu_array = ModuleImuArray(pybullet, body_id)
samples = imu_array.sample(timestamp_s)

# imu_1座標系で表した重力ベクトル [m/s²]
gravity_imu = samples[1].gravity_imu_m_s2
```

ここで取得する値は下向きの重力場ベクトルです。実IMUの加速度計が静止時に出力する比力は、理想状態ではこれと逆向きになります。任意のリンクへIMUを付ける場合は `--imu-link LINK_NAME` を繰り返して指定できます。

既定モデルは `src/snake_description/urdf/snake.xacro` です。別モデルは `--model path/to/model.urdf` または `--model path/to/model.xacro` で指定できます。機体をワールドへ固定しない場合は `--floating-base` を追加します。

標準ライブラリだけで実行できる前処理テストは次の通りです。

```bash
python3 -m unittest discover -s algorithm_test -v
```

## 実機寄せパラメータ

`snake.xacro` は現在、次の一次近似で設定しています。

- 6モジュールを各約 `1.0 kg`（LiDARを含む全体で約 `6.0 kg`）
- 関節サーボ: FEETECH STS3215-C018、12 V
- STS3215堵転トルク: `2.941995 N·m`
- lift堵転トルク: `5.88399 N·m`（同軸のサーボ2個分）
- 定格トルク: `0.980665 N·m`（連続負荷を考える際の目安）
- 無負荷速度: `4.7171 rad/s`
- 一般的な乾いたゴムタイヤの初期摩擦係数: `0.9`
- FDM樹脂外装の初期摩擦係数: `0.5`

30 kgf·cmはサーボ1個あたりの堵転時ピーク値です。現在のliftは同軸2個分を加算していますが、Gazebo上で長時間このトルクを出し続けられるモデルは熱的には楽観側です。また、駆動輪モータのトルク・減速比・最高回転数は未設定です。階段上りの成否を評価する前に、実測したタイヤ摩擦と駆動輪仕様を反映してください。
