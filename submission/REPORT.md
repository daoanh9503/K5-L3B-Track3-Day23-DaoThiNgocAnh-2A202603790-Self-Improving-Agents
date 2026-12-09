# Báo cáo quyết định

## Điều kiện đo

| Mục | Ghi nhận |
|---|---|
| Mode và model thực dùng | _(điền)_ |
| Lý do chọn ngưỡng trước val | Chốt trước khi có ứng viên và trước khi chạy val, để kết quả val không chi phối tiêu chuẩn. Chọn đúng ngưỡng mẫu trong khoảng cho phép của BENCHMARK: min_net_gain = 4 (b − c ≥ 4, tức +10 pp trên 40 cặp, đủ rõ so với dao động), max_broken = 2 (không để tăng ròng che việc làm hỏng nhiều bài), max_protected_broken = 0 và max_critical = 0 (cố định), max_token_increase_pct = 20 (không “cải thiện” bằng cách nhồi context), require_significance = false với alpha = 0,10 (40 cặp là ít mẫu nên p chỉ báo cáo, không làm điều kiện cứng), smoke_required = 3 (cố định). |
| Có dùng ứng viên mẫu hoặc sửa tay không | _(điền)_ |

## Bảng từ bằng chứng

Chạy `python run.py report-tables` để sinh bảng sau. Không sửa tay.

<!-- tables:auto -->
| Chỉ số | Kết quả |
|---|---|
| Cấu hình khóa, ứng viên và cụm dev | _(điền)_ |
| Dự đoán, bảng ghép cặp và thống kê | _(điền)_ |
| Token, quyết định và rollback | _(điền)_ |
<!-- /tables:auto -->

## Lập luận

| Mục | Phân tích |
|---|---|
| Mỗi câu thêm vào dựa trên bằng chứng dev nào (task_id, bạn thấy gì) | Câu 1 (chunking): dev-chunk-50ce085b3a, dev-chunk-5a0b7d48d0, dev-chunk-f227677edf — qua test visible nhưng trượt evaluator ở tag edge_empty; issue ghi “Reject empty input and nonpositive size”. Câu 2 (dedupe): dev-dedupe-0ca8583033, dev-dedupe-8b4a15e2ea, dev-dedupe-d3da4beb4a — trượt evaluator ở tag edge_order; issue ghi “Keep the first occurrence of each item in encounter order”. Câu 3 (moving average): dev-moving-average-67f4d2b7bd, dev-moving-average-e03ee8f35c, dev-moving-average-fb26dc304b — trượt evaluator ở tag edge_window; issue ghi “Reject a nonpositive window and a window longer than the input, including empty input”. Prompt v0 có câu riêng cho pagination, timestamp, money, name, settings nhưng không có cho ba họ này. target_cluster ghi chunk:edge_empty vì idea.json chỉ nhận một cụm; ba câu cùng kiểm một giả thuyết (thiếu ràng buộc biên cho các họ chưa có câu riêng). |
| Quyết định là gì, mỗi lý do ứng với ngưỡng nào | _(điền)_ |
| Δpass và Δtoken: dự đoán so với đo thật | _(điền)_ |
| Bài nào đổi đạt/trượt, thuộc nhóm lỗi nào. Nêu ít nhất một bài bị làm hỏng (c), nếu không có ghi c = 0 | _(điền)_ |
| Val còn hạn chế gì (ít mẫu, thiên lệch khi chọn ứng viên) | _(điền)_ |
| Held-out so với val, chưa có thì ghi CHƯA ĐO | _(điền)_ |
| Bước tiếp theo và cách kiểm chứng | _(điền)_ |
