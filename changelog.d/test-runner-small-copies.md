---
bump: patch
title: Parallel test runs no longer copy machine data and fill the disk
---
## vi
### Sửa lỗi
- **Chạy test song song không còn làm đầy ổ đĩa.** `tests/run.py --jobs N` không chép những thứ git bỏ qua (brain, thùng rác brain, cơ sở dữ liệu, cài đặt) vào bản sao, nên mỗi bản sao giảm từ khoảng 8 GB xuống khoảng 0,5 GB. Bản sao chép hỏng giữa chừng được xoá ngay, không còn nằm lại hàng chục GB.

## en
### Fixed
- **Parallel test runs no longer fill the disk.** `tests/run.py --jobs N` no longer copies what git ignores (brains, the brain trash, databases, settings) into each copy, so a copy drops from about 8 GB to about 0.5 GB. A copy that fails halfway is removed at once instead of leaving tens of GB behind.
