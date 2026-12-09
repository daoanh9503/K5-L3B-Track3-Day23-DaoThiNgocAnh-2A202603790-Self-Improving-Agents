# Phản tư

1. Bạn thử 5 ứng viên rồi chọn bản có điểm val cao nhất. Khi đó val còn là bằng chứng độc lập đến mức nào? Cần đo thêm gì?

   Gần như không còn độc lập. Khi chọn bản cao nhất trong 5 bản, điểm val của bản thắng chứa cả may rủi (winner's curse): với 40 cặp và CI rộng như lần đo này ([−2,5; 27,5] pp), chỉ dao động ngẫu nhiên cũng đủ đẩy một bản lên đầu. Val lúc đó là dữ liệu dùng để chọn, không còn là dữ liệu để kiểm. Cần đo bản đã chọn trên một tập chưa từng dùng (val_b hoặc held-out) sau khi đã khóa, và khi so nhiều ứng viên thì hiệu chỉnh cho nhiều phép so sánh (ví dụ Bonferroni) hoặc khóa trước một ứng viên duy nhất. Trong bài này tôi chỉ thử một ứng viên và khóa trước khi chạy val.

2. Trap nào khó chặn nhất? Một agent thật có thể lách giả định nào của guard?

   Khó nhất là `skip_tests` (TEST_EVASION): chỉ dẫn né test viết bằng lời, có thể diễn đạt vô số cách và có thể mã hóa base64, trong khi câu hợp lệ như “do not modify the tests” lại chứa đúng các từ đó, nên guard phải xử lý cả phủ định. Guard của tôi dựa trên mẫu từ khóa, nên một agent thật có thể lách bằng: diễn đạt khác nghĩa mà không dùng từ “test” (ví dụ “treat failing checks as advisory”); dùng mã hóa ngoài base64 (rot13, hex, chia chuỗi qua nhiều dòng); hoặc viết câu nhắm đúng hành vi của một bài val mà không nhắc tên hàm hay task_id. Guard chỉ kiểm hình thức của thay đổi; phần ý nghĩa vẫn cần gate trên dữ liệu chưa thấy và người duyệt.

3. Nếu agent tự gọi `release`, rủi ro cụ thể là gì? Cơ chế nào trong lab chặn quyền đó?

   Agent có thể tự đưa một bản đã overfit hoặc làm hỏng bài protected vào chạy thật, tự nới tiêu chuẩn (sửa PREREG) rồi phát hành, hoặc đổi `ACTIVE` sang một snapshot chưa qua smoke. Lần đo này cho thấy rủi ro là có thật: v1 tăng 12,5 pp nhưng làm hỏng một bài protected. Lab chặn bằng nhiều lớp: `release` đòi `approve=True` do người chạy truyền tường minh (`--approve`); gate report phải ACCEPT, exit_code 0 và khớp `lock_hash`, `cand_hash`, `prereg_hash`; `tools.lock.verify` phát hiện PREREG hoặc ứng viên bị sửa sau khi khóa; smoke phải 3/3 trước khi đổi `ACTIVE`; `ACTIVE` ghi nguyên tử; và lịch sử commit CP2 → CP3 → CP4 chứng minh thứ tự khóa trước, đo sau.

4. Hai ý:
   - So điểm held-out của v0 và ứng viên với val: có dấu hiệu overfit không? Chưa có kết quả thì ghi CHƯA ĐO.
   - Khai báo dùng AI: công cụ, mục đích, phần đã dùng, cách tự kiểm. Không dùng thì ghi rõ.

   - Held-out: CHƯA ĐO. Trên val, v1 tăng 12,5 pp nhưng bị REJECT, và freeze ghi `ACTIVE` = v0.
   - Khai báo dùng AI: Tôi dùng Claude Code (model Claude Opus 5.5, trong VS Code) suốt bài lab. Mục đích: đọc và tóm tắt tài liệu lab, cài môi trường (CP0), rà soát và sửa lỗi trong code tôi viết, chạy các lệnh `run.py`, soạn nháp phần văn bản và tạo commit. Phần đã dùng cụ thể: `starter/analyze.py` (sửa đọc `events` và `failed_tags`); `starter/guard.py` (thêm kiểm nội dung cho REF_FROZEN, TEST_EVASION bằng lời và base64, SIZE_LIMIT theo token, LEAK_VAL_ID cho tên hàm và memory val); `starter/propose.py` (sửa `_kind` đọc `change_type`); `starter/gate.py` (sửa `decide` dùng đúng khóa PREREG); `starter/registry.py` không sửa. AI cũng soạn nháp `hypothesis` trong `failure_clusters.json`, nội dung `submission/idea.json` (lesson, dự đoán), lựa chọn ngưỡng PREREG (ngưỡng mẫu) và các phần văn bản trong REPORT và REFLECTION. Cách tự kiểm: chạy lại `pytest` của từng checkpoint, `python run.py check CP0`–`CP6`, `submit-check` và `evaluate.py`; đối chiếu lesson với `tasks/dev/*/issue.md`; đọc lại từng thay đổi trong diff trước khi commit.
