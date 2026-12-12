# pathway-skill：证据约束的生物机制与通路图

本 Skill 将科学判断与确定性绘图分离：Agent 阅读实际论文、任务说明、表格和原始图，编写带来源的机制图中间表示；Python 流程负责区室布局、视觉语义、引文回查、SVG 编辑、真实导出和结果合同校验。不会根据通路名称或领域记忆自动补画关系。

## 1. 调用

正式运行环境每次只处理一个案例：

```sh
python3 /skills/weekly-skill/run.py prepare \
  --case /input/case.json --task /input/task.md --input-dir /input \
  --work /app/work --out /app/output

python3 /skills/weekly-skill/run.py build \
  --case /input/case.json --task /input/task.md --input-dir /input \
  --work /app/work --out /app/output --graph /app/work/graph.json
```

`prepare` 生成环境探针、来源索引、按页提取文本、阅读包、未审阅草稿和有效的部分结果。Agent 将草稿复制为 `graph.json`，依据原件完成科学审阅后，才运行 `build`。首次构建保持 `_review.visual=false`；检查实际 PNG/SVG 后改为 `true` 并重新构建。任何后续修改都需要重新进行视觉审阅。

## 2. 中间表示

字段详见 `schema/graph.schema.json`。

- `requirements`：把任务拆成可核查要求，以 `represented`、`not_applicable` 或 `missing` 记录状态，并映射到现有 `entity_ids`、`edge_ids`、`zone_ids`。该表用于发现漏画的分支、反馈、编辑要求或导出要求。
- `zones`：仅列有材料依据的区室，顺序即图面纵向顺序。膜区使用 `role=membrane`；真正的跨膜实体还需 `transmembrane=true`。没有区室论断时使用空数组和 `compartment=main`，不强行添加四层结构。
- `entities`：`id` 是图内唯一标识，`name` 保留来源写法；`kind` 支持 gene、protein、complex、cell、rna、metabolite、ion、drug、organelle 和 other。基因/RNA 使用斜体，蛋白使用正体。不同位置或修饰状态可以是不同节点实例，但不得把基因与蛋白、复合物与家族成员混为一类。
- `edges`：仅支持 activate、inhibit、bind、modify、transport。结合为非定向双圆点；抑制为 T 端；修饰保留 phosphorylation、ubiquitination 等标签；转运使用虚线开放箭头。反馈设置 `feedback=true`，科学不确定性设置 `uncertain=true`。
- `source_review`：每个来源 ID 均标记 reviewed、partial 或 not_used；后两者必须说明理由。图像型来源需直接检查原始像素，空文本不能冒充已读。
- `_review`：科学审阅和视觉审阅分别记录。脚本不能替代 Agent 判断引文是否真正支持所画的实体类型、方向和区室。
- `contract_values`：只填自动映射无法覆盖的字段，类型须遵循该字段原始规范；不得覆盖规范状态、证据或清单字段。

### 证据与数据编码

每条实体和边均须给出：

```json
{
  "source": "唯一的 source_id、文件名或原始路径",
  "page": 3,
  "quote": "在该页逐字出现的原文",
  "claim": "这条引文支持的具体图面论断"
}
```

也可使用 line、row、field、section 或 json_pointer，但定位器必须真实解析：section 对应 Markdown 标题；field 对应 JSON 字段路径，或 CSV/TSV 中与显式 row 共同定位的列名；json_pointer 按 RFC 6901 解析。页码必须为整数，禁止小数截断或定位失败后退回全文搜索。逐字命中记为 `exact`；仅空白差异命中记为 `whitespace_normalized`。来源别名不唯一、页码越界、引文或 claim 缺失均阻止完成。表达量、活性、丰度、置信度、证据强度、时间和浓度等数值，以及数据通道引用的任意自定义数值字段，必须出现在该对象的引文中。

`legend_encoding.channels` 同时驱动图元和图例。节点形状/字体编码实体类别，边端点/线型编码关系；`node.fill`、`node.size` 和 `edge.stroke_width` 仅在提供数据时启用连续或分类映射。缺失值采用明确登记的中性样式，不归入任意数值等级。`data_map.json` 将数据标记连接到原对象及其证据。

## 3. 保留来源的 SVG 编辑

编辑模式不重画整图。`base_svg` 必须指向实际输入 SVG，`edits` 支持：

| 操作 | 必要字段 | 用途 |
|---|---|---|
| `set_text` | `id`, `text` | 修改文本元素或包含文本的组 |
| `set_attribute` | `id`, `name`, `value` | 修改样式、标记、路径等属性；禁止事件和外部引用 |
| `move` | `id`, `dx`, `dy` | 在原变换后追加平移 |
| `remove` | `id` | 删除明确要求移除的元素并保留尾部文本 |
| `append` | `parent_id`, `xml` | 在现有父元素末尾追加一个有唯一 ID 的 SVG 元素 |

编辑模式还须建立完整的图元映射：图题使用 `title_svg_id`；区室使用 `svg_id`/`label_svg_id`；实体和边使用各自的 `svg_id`/`label_svg_id`，并写入与 graph 一致的 data-entity-id、data-edge-id、data-kind、data-compartment、data-src、data-dst 等属性。边的实际 stroke、stroke-dasharray、marker-start/marker-end 和图例必须与关系类型一致；内联 CSS 按覆盖优先级计算，含语义覆盖的全局样式表需先转换。`legend_encoding.svg_ids` 以 `entity:<kind>`、`edge:<kind>` 指向实际图例文本。

`source_index.json` 列出输入 SVG 的现有 ID，辅助建立 `svg_inventory`。原图和编辑后图中的每个非结构 ID 都必须被图元/图例映射、被明确删除，或在 `svg_inventory.ignored` 中给出装饰性忽略理由；从 edges 数组省略旧边不能绕过检查。跨膜实体与膜元素使用实际 SVG 坐标验证。

每次操作记录前后值。完成后，从原树和编辑树中仅剔除预期编辑目标，对其余完整 XML 树做规范化哈希比较，覆盖无 ID 元素。`source_original.svg` 保留输入原件，`edit_report.json` 保存操作与保留性检查。词法命名空间或格式化变化不等同于科学内容变化；视觉效果仍须检查真实渲染图。

## 4. 输出

`/app/output` 包含：

- `figure.svg`：分层、唯一 ID、原生文本的可编辑源文件；编辑案例另附 `source_original.svg`。
- `figure.pdf`、`figure.png`：当前 SVG 的真实导出，PNG 默认 200 dpi。
- `entities.json`、`edges.json`：语义、证据与当前几何；`legend_encoding.json`、`data_map.json`：视觉映射。
- `evidence.json`、`sources.json`、`requirements.json`、`coverage.json`：来源定位、内容版本和任务覆盖。
- `change_log.json`、`uncertainty.json`、`edit_report.json`（编辑模式）：变更与限制。
- `probe.json`、`font_report.json`、`export_report.json`、`verification.json`、`manifest.json`：环境、字体、导出、检查和当前文件哈希。
- `result.json`：根部包含 `case_id`、提供的 `case_version`、全部原输出合同字段、主产物、证据、状态、不确定性和修改记录。

题目指定其他文件名时，脚本在输出目录内生成副本并核对哈希。未知必填字段不能自动猜测，须由 Agent 在 `contract_values` 中提供有依据的 typed value，或记录 `missing_information`。

## 5. 状态与降级

- `parse.status`：输入读取/文本提取状态，可为 ok、partial、failed。
- `case_status`：案例完成状态。必要输入缺失为 blocked；科学、合同、布局或导出检查失败为 incomplete；未处理运行故障为 failed；只有零失败检查且无未解决必填缺失时才为 complete。文本提取为 partial 不妨碍在原件已直接审阅后完成，但必须在来源审阅中说明。
- PDF 文本优先使用 `pdftotext -layout`，其次 PyMuPDF；扫描件或图片需要原始视觉检查或可用 OCR，不将空文本当成已读。
- PDF 导出依次尝试 CairoSVG、librsvg、Inkscape、LibreOffice、PyMuPDF；PNG 优先由当前 PDF 使用 `pdftoppm` 生成，再以 PyMuPDF/CairoSVG 降级。
- 字体按实际字符集测量覆盖，找到首选完整字体即停止。PDF 检查嵌入字体和标签回读，PNG 检查签名、像素差异和宽高比。

所有降级和失败都写入报告。脚本不访问外部模型服务，不在运行期安装依赖，不依赖此公开仓库或作者个人文件。

## 6. 合成示例与自检

`examples/` 只含明确标注的合成软件夹具，不是正式案例、预制答案或生物学参考。调用方式见 `examples/README.md`。

```sh
python3 selftest.py
python3 check_pack.py .
```

自检覆盖完整创建、重复构建、显式空必填列表、缺失输入、非法关系、错误定位、小数页码、动态数值来源、别名冲突、膜带多节点、首次命名校验文件、旧产物清理，以及保留源 SVG 编辑；负例还包括只改标签、省略旧边和内联 CSS 覆盖。所有测试输出仅写临时目录。它验证软件行为，不证明正式隐藏案例表现或任何分数。

## 7. 适用范围与维护

适用于有来源材料的线性、分支、反馈和跨区室机制图，以及对现有 SVG 的定点科研编辑。复杂多细胞空间结构、超大网络、原始位图重绘和无来源机制推断不属于可自动保证的范围；这些情形应保留部分结果并明确限制。密集图可用 `rank`、`order`、`x`、`y` 调整布局，修改后仍需通过碰撞和视觉检查。

维护修改应同步更新 `SKILL.md`、本说明、JSON Schema 和合成回归。发布前检查所有资源为 UTF-8/LF 文本，无软链接、缓存、运行日志或二进制；正式运行产生的 SVG/PDF/PNG 仅位于输出目录，不放入 Skill 资源包。
