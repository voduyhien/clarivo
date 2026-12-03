# Hướng dẫn Git, GitHub và quy trình làm việc với Claude Code

## 1. Cài đặt một lần (macOS)

```bash
# Homebrew nếu chưa có: https://brew.sh
brew install git gh uv node
git config --global user.name  "Vo Duy Hien"
git config --global user.email "email-cua-anh@example.com"
git config --global init.defaultBranch main
gh auth login            # chọn GitHub.com → HTTPS → đăng nhập bằng trình duyệt
npm install -g @anthropic-ai/claude-code   # hoặc cách cài đặt Claude Code anh đang dùng
```

## 2. Tạo repo từ bộ khung này

```bash
cd ~/Clarivo                        # thư mục dự án (đường dẫn của anh)
unzip ~/Downloads/clarivo-starter.zip   # giải nén bộ khung vào đây
git init
git add .
git commit -m "chore: project skeleton, docs, ADRs, CI, Claude Code config"
gh repo create clarivo --private --source=. --push
```

### Bảo vệ nhánh main (làm một lần trên GitHub)
Settings → Branches → Add branch ruleset cho `main`:
- Require a pull request before merging
- Require status checks to pass → chọn các job của CI
- Block force pushes

Từ đây không ai (kể cả Claude Code) đẩy thẳng vào `main` được — mọi thay đổi đi qua PR và CI.

## 3. Vòng làm việc cho mỗi task

```
main ──●───────────────●──────────●─────►
        \             / (squash)   \
         ●──●──●──●──●              ●──●── ...
         feat/p1-sweep               feat/p1-deconv
```

1. Mở terminal ở thư mục repo, chạy `claude`.
2. Gõ prompt của task (copy từ `docs/phases/phase-X-*.md`), thường bắt đầu bằng `/task X.Y`.
3. Claude Code tạo nhánh, lên kế hoạch → **anh đọc và duyệt kế hoạch** (đây là bước quan trọng nhất).
4. Claude Code viết test trước, viết code, chạy `make check`, commit nhỏ.
5. Anh xem lại thay đổi: `git diff main...HEAD` hoặc trên GitHub.
6. Cho reviewer độc lập: gõ *"Dùng subagent reviewer review nhánh này"*.
7. Đồng ý → Claude Code `git push` + `gh pr create` (sẽ hỏi anh trước).
8. Đợi CI xanh → anh merge trên GitHub (chọn **Squash and merge**) → xoá nhánh.
9. Về máy: `git switch main && git pull`.

## 4. Cuối mỗi giai đoạn

1. Trong Claude Code: `/gate X` → đọc `docs/gates/phase-X-gate.md`.
2. Làm các mục "NEEDS HIỂN" (đo, nghe, đối chiếu REW…), ghi kết quả vào file gate.
3. Đạt → gắn tag:
   ```bash
   git switch main && git pull
   git tag -a v0.X-<tên> -m "Phase X passed"
   git push origin v0.X-<tên>
   ```
4. Chưa đạt → tạo task sửa, không sang giai đoạn sau.

## 5. Mẹo khi làm với Claude Code

- **Mỗi phiên một task.** Xong task thì `/clear` để bắt đầu phiên mới sạch ngữ cảnh.
- **Duyệt kế hoạch kỹ hơn duyệt code.** Sửa hướng ở kế hoạch rẻ hơn nhiều so với sửa code.
- **Câu hỏi âm học thì anh là người quyết.** Nếu Claude đưa giả định về tiêu chuẩn hay thuật toán, yêu cầu nó
  trích nguồn; chỗ nào không chắc bắt nó ghi rõ.
- **Quyết định mới → ADR mới.** Gõ: *"Viết ADR cho quyết định X theo docs/adr/0000-template.md"*.
- **Khi Claude đi lạc:** nhấn Esc để dừng, nói lại mục tiêu, hoặc `git restore .` / `git switch main` để bỏ thay đổi.
- **Không commit dữ liệu khách hàng** (đã chặn trong .gitignore: `*.clarivo`, `measurements/`, `bench-data/`).

## 6. Lệnh Git hay dùng

| Việc | Lệnh |
|---|---|
| Xem trạng thái | `git status` |
| Xem thay đổi so với main | `git diff main...HEAD` |
| Lịch sử gọn | `git log --oneline --graph -20` |
| Chuyển nhánh | `git switch <nhánh>` |
| Bỏ thay đổi chưa commit | `git restore .` |
| Cập nhật main | `git switch main && git pull` |
| Xem PR / CI | `gh pr view --web`, `gh pr checks` |
