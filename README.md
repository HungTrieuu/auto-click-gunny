# Auto Click Gunny

Bot Python dùng OCR để đọc thông số trên màn hình, tính góc/lực bắn và điều khiển bàn phím tự động.

## Yêu cầu

- Windows
- Python 3.10 trở lên
- Cửa sổ game phải được đặt đúng vị trí đã cấu hình

## Cài đặt lần đầu

Mở PowerShell tại thư mục dự án và chạy:

```powershell
cd D:\Code\auto-click-gunny
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Nếu PowerShell không cho kích hoạt môi trường ảo, chạy lệnh sau trong cửa sổ hiện tại rồi thử lại:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

EasyOCR có thể cần tải model trong lần chạy đầu tiên, vì vậy lần đầu khởi động có thể lâu hơn bình thường và cần kết nối Internet.

## Chạy bằng giao diện

```powershell
cd D:\Code\auto-click-gunny
.\.venv\Scripts\Activate.ps1
python bot_dashboard.py
```

Sau khi giao diện xuất hiện:

1. Mở game và đặt cửa sổ game đúng vị trí.
2. Bấm **Start Bot** để chạy.
3. Bấm **Stop Bot** hoặc nhấn **ESC** để dừng.

> **Cảnh báo:** Bot điều khiển bàn phím thật. Nên thử trong phòng riêng và luôn sẵn sàng nhấn **ESC**.

## Cấu hình tọa độ cho giao diện

Giao diện hiện lấy cấu hình mặc định từ `DEFAULT_RUNTIME_CONFIG` trong `bot_dashboard.py`:

```python
DEFAULT_RUNTIME_CONFIG = RuntimeConfig(
    wind_region=OCRRegionConfig(name="wind", x=100, y=200, width=120, height=50),
    power_region=OCRRegionConfig(name="power", x=250, y=200, width=120, height=50),
    player_x=120.0,
    player_y=340.0,
    target_x=510.0,
    target_y=280.0,
)
```

Ý nghĩa các giá trị:

- `wind_region`: vùng màn hình chứa số gió.
- `power_region`: vùng màn hình chứa số lực, nếu có.
- `player_x`, `player_y`: tọa độ nhân vật.
- `target_x`, `target_y`: tọa độ mục tiêu.
- Tọa độ màn hình bắt đầu từ góc trên bên trái: `x` tăng sang phải, `y` tăng xuống dưới.
- Vùng OCR có định dạng: `x`, `y`, `width`, `height`.

Các giá trị mặc định chỉ là ví dụ và thường phải chỉnh theo độ phân giải, vị trí cửa sổ game và giao diện đang dùng.

## Chạy bằng dòng lệnh

Cách này cho phép truyền tọa độ mà không phải sửa mã nguồn:

```powershell
python main_bot.py `
  --wind-x 100 --wind-y 200 --wind-width 120 --wind-height 50 `
  --power-x 250 --power-y 200 --power-width 120 --power-height 50 `
  --player-x 120 --player-y 340 `
  --target-x 510 --target-y 280
```

Bốn tham số `--power-*` là tùy chọn. Nếu dùng vùng lực thì phải truyền đủ cả bốn:

- `--power-x`
- `--power-y`
- `--power-width`
- `--power-height`

Một số tùy chọn hiệu chỉnh khác:

```text
--base-angle-deg 0
--angle-seconds-per-degree 0.02
--power-key space
--power-seconds-per-unit 0.01
--ocr-languages en
```

Xem toàn bộ tham số:

```powershell
python main_bot.py --help
```

## Những lần chạy sau

Chỉ cần:

```powershell
cd D:\Code\auto-click-gunny
.\.venv\Scripts\Activate.ps1
python bot_dashboard.py
```

## Dừng khẩn cấp

Nhấn **ESC**. Nếu bot vẫn chưa dừng, quay lại cửa sổ PowerShell và nhấn `Ctrl+C`.

