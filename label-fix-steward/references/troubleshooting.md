# 排错手册（按出现频率排序）

1. **prepare 阶段 exit 1, input image not found**
   `find_image` 认得的字段都 miss 且输入目录图片不唯一。用 `--image-root` 指到素材目录，
   或在 case.json 旁确认真实文件名后给 `--overrides` 不行——直接检查 case.json 的图字段名
   （对照 references/case-contract.md §1），必要时软链/复制为 original.png。

2. **labels without bbox**
   案例只有文字位置说明。跑 `python3 scripts/crop_preview.py <原图> /app/work/prev --grid 3`，
   逐块看图定位；或 `--plan /app/work/case_plan.json` 直接按标签裁片。写 overrides.json：
   `{"labels":[{"id":"L1","bbox":[x0,y0,x1,y1]}]}`，重跑加 `--overrides`。
   坐标从图左上角起，框完整包住旧字（含上下标），四周留 2–4 px。

3. **cannot fit any approved slot at the required size**
   长标签。自动扩边（15/30/45%）已用尽。在 overrides 给该标签显式 `slots`：
   `{"labels":[{"id":"L1","slots":[[x0,y0,x1,y1]]}]}`——指向旁边空白区；
   或调 `"size_px": 24, "min_size_px": 12`，或 `"max_lines": 4`。不得删字/删单位。

4. **no selected font covers a complete row; missing U+xxxx**
   缺字形。先 `python3 scripts/find_fonts.py --sample "<案例全部目标文字>"` 看哪个码位缺；
   拉丁字符缺 → 换 `--latin` 名单；中文缺 → 环境无 CJK 字体，走 edit-prompt.md B 路径。

5. **old-text collar is not a uniform background**
   旧字下有网格线/纹理。默认 `auto` 会降级 dominant；仍失败说明底色变化剧烈，
   用 edit-prompt.md A 路径产补片（kind=patch）。

6. **dominant background covers only N%**
   旧字占框比例过大或底纹复杂。加大 old_box（把周边底色包进来）或改用 patch。

7. **pixels changed outside the authorized removal and ink boxes**
   理论上不会发生（合成只写 mask 内）。出现即 bug：保留 work/render_plan.json 与
   layout_audit.json，从原图重跑；仍复现则该标签改走 patch。

8. **PNG round trip changed ...**
   保存元数据导致像素变化。脚本会拒绝交付，去掉 icc/dpi 元数据重试（自动进行），
   仍失败则 status=partial。

9. **verify 的 ssim 低但 outside_changed=0**
   numpy 的 SSIM 在掩膜外计算；两者矛盾时以 outside_changed 为准并复查 mask。

10. **result.json missing_required_paths**
    emit_result 已自动物化契约文件名；仍缺 → 看契约描述里是否有非常规文件名，
    手工复制并登记。

11. **超时风险**
    任何时候先确保 /app/output 已有合法 result.json + figure（即便 partial），再迭代。
