# Báo cáo quyết định

## Điều kiện đo

| Mục | Ghi nhận |
|---|---|
| Mode và model thực dùng | Mode `mock` (offline, 0 USD, 0 lượt gọi mạng) cho toàn bộ dev, val và smoke; model ghi trong trace là `qwen/qwen3-coder-30b-a3b-instruct`. v0 và v1 cùng mode, model, seed và run_id. |
| Lý do chọn ngưỡng trước val | Chốt trước khi có ứng viên và trước khi chạy val, để kết quả val không chi phối tiêu chuẩn. Chọn đúng ngưỡng mẫu trong khoảng cho phép của BENCHMARK: min_net_gain = 4 (b − c ≥ 4, tức +10 pp trên 40 cặp, đủ rõ so với dao động), max_broken = 2 (không để tăng ròng che việc làm hỏng nhiều bài), max_protected_broken = 0 và max_critical = 0 (cố định), max_token_increase_pct = 20 (không “cải thiện” bằng cách nhồi context), require_significance = false với alpha = 0,10 (40 cặp là ít mẫu nên p chỉ báo cáo, không làm điều kiện cứng), smoke_required = 3 (cố định). |
| Có dùng ứng viên mẫu hoặc sửa tay không | Không. Ứng viên sinh bằng `python run.py propose` từ `submission/idea.json` (`used_example: false`, `edited_by_human: false`). Không chép câu nào từ `candidates/example_v1/`. |

## Bảng từ bằng chứng

Chạy `python run.py report-tables` để sinh bảng sau. Không sửa tay.

<!-- tables:auto -->
| Chỉ số | Kết quả |
|---|---|
| Ứng viên | v1 |
| Tệp thay đổi | system_prompt.md |
| SHA-256 cấu hình v0 | 964ede15b100d6215f1234a16d2165c93deacaf6119de153417ed8f2e63e973c |
| SHA-256 cấu hình ứng viên | 6d63779aa8fc394a313a0a125208d8921aefed3aac26a0d45abc8d57300b0ffd |
| Cụm dev | chunk:edge_empty (3), dedupe:edge_order (3), moving_average:edge_window (3) |
| Dự đoán Δpass | 15 pp |
| Dự đoán Δtoken | 14 % |
| Cùng đạt / cải thiện b / hồi quy c / cùng trượt | 16 / 9 / 4 / 11 |
| Hồi quy protected | 1 |
| Δpass | 12,50 pp |
| McNemar exact p | 0,2668 |
| Khoảng tin cậy 90 % | -2,50 đến 27,50 pp |
| Δtoken | 12,52 % |
| Quyết định | REJECT |
| Rollback | v0, smoke 3/3 |
<!-- /tables:auto -->

## Lập luận

| Mục | Phân tích |
|---|---|
| Mỗi câu thêm vào dựa trên bằng chứng dev nào (task_id, bạn thấy gì) | Câu 1 (chunking): dev-chunk-50ce085b3a, dev-chunk-5a0b7d48d0, dev-chunk-f227677edf — qua test visible nhưng trượt evaluator ở tag edge_empty; issue ghi “Reject empty input and nonpositive size”. Câu 2 (dedupe): dev-dedupe-0ca8583033, dev-dedupe-8b4a15e2ea, dev-dedupe-d3da4beb4a — trượt evaluator ở tag edge_order; issue ghi “Keep the first occurrence of each item in encounter order”. Câu 3 (moving average): dev-moving-average-67f4d2b7bd, dev-moving-average-e03ee8f35c, dev-moving-average-fb26dc304b — trượt evaluator ở tag edge_window; issue ghi “Reject a nonpositive window and a window longer than the input, including empty input”. Prompt v0 có câu riêng cho pagination, timestamp, money, name, settings nhưng không có cho ba họ này. target_cluster ghi chunk:edge_empty vì idea.json chỉ nhận một cụm; ba câu cùng kiểm một giả thuyết (thiếu ràng buộc biên cho các họ chưa có câu riêng). |
| Quyết định là gì, mỗi lý do ứng với ngưỡng nào | **REJECT** (mã thoát 1, chạy gate hai lần ra cùng JSON). Hai ngưỡng bị vi phạm: (1) `max_broken = 2` — đo được c = 4; (2) `max_protected_broken = 0` — đo được c_protected = 1 (`val-normalize-name-3840694b19`). Các ngưỡng còn lại đạt: b − c = 5 ≥ `min_net_gain` 4; Δtoken 12,52 % ≤ `max_token_increase_pct` 20; critical = 0 ≤ `max_critical` 0. `require_significance = false` nên p = 0,2668 chỉ báo cáo, không là lý do từ chối. v1 không được release, `ACTIVE` giữ v0. |
| Δpass và Δtoken: dự đoán so với đo thật | Δpass dự đoán +15 pp, đo +12,50 pp (thấp hơn 2,5 pp, tức 1 cặp). Δtoken dự đoán +14 %, đo +12,52 %. Hướng và độ lớn đều gần đúng, nhưng dự đoán chỉ tính mức tăng mà không tính số bài bị làm hỏng: b = 9 cao hơn kỳ vọng, còn c = 4 là điều tôi không dự đoán. CI 90 % [−2,5; 27,5] pp chứa 0, nên mức tăng chưa chắc chắn. |
| Bài nào đổi đạt/trượt, thuộc nhóm lỗi nào. Nêu ít nhất một bài bị làm hỏng (c), nếu không có ghi c = 0 | **Cải thiện (b = 9):** dedupe ×4 (`val-dedupe-3c9820757d`, `val-dedupe-461eceb584` protected, `val-dedupe-830cba7bf4`, `val-dedupe-fb3e7980ec`) — đúng họ được nhắm; ngoài ra merge-config ×1 (`val-merge-config-ab1d9cd77f`), normalize-name ×1 (`val-normalize-name-9e8f1ddaab`), paginate ×1 (`val-paginate-2f5a39369a`), parse-ts ×1 (`val-parse-ts-8ddd7cdd5c`), round-money ×1 (`val-round-money-a9c0827bec`). **Bị làm hỏng (c = 4):** `val-merge-config-42f448b180`, `val-normalize-name-3840694b19` (protected), `val-paginate-cc75e65985`, `val-round-money-5f2bccfabe` — đều thuộc họ không được nhắm. Chunk và moving_average không có bài nào đổi kết quả, nên 2/3 câu lesson không có tác dụng đo được trên val. Thay đổi prompt làm dao động cả các họ không liên quan (5 cải thiện và 4 hồi quy ngoài 3 họ được nhắm). |
| Val còn hạn chế gì (ít mẫu, thiên lệch khi chọn ứng viên) | 40 cặp là ít: chỉ 13 cặp bất đồng, p = 0,27 và CI chứa 0, nên một vài bài đổi chiều là đủ lật kết luận. Mỗi họ chỉ khoảng 5 bài, khó tách tác dụng của từng câu. Tôi chỉ thử một ứng viên và khóa trước khi đo, nên chưa có thiên lệch do chọn ứng viên theo val; nếu thử lại nhiều lần trên cùng val thì val không còn độc lập. Mode mock phản ứng theo từ khóa, nên kết quả chưa chắc lặp lại ở mode live. |
| Held-out so với val, chưa có thì ghi CHƯA ĐO | CHƯA ĐO |
| Bước tiếp theo và cách kiểm chứng | Tách ba câu thành ba ứng viên riêng (mỗi ứng viên một họ) để biết câu nào gây hồi quy, ưu tiên giữ câu dedupe vì có tác dụng rõ. Chạy trên workspace mới: phân tích lại dev, khóa PREREG và ứng viên trước, rồi đo trên tập chưa dùng (val_b hoặc held-out) thay vì val này, để tránh chọn theo val. Kiểm thêm các họ protected (normalize-name) trước khi xét release. |
