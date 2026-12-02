# 社区版画工坊描线卡

作者按顺序录入描线，校样员核对每条格边的叠色并冻结稿件。台手装纸领步，值班员可为在制卡指定更正稿。交件员核对实际纸面并按号查领成品与逐笔出处。

## 运行

使用 Python 3.11 标准库。在项目根目录执行正常回归和演示。

```sh
python3 -B check_project.py
python3 -B initialize.py demo
```

`check_project.py` 由运行平台提供。直接运行测试包可用 `python3 -B -m unittest discover -s tests -t . -v`。演示创建临时目录和三个本机 HTTP 监听器，实际初始化样例、制作单稿、办理换稿、封件并查领。

可在同一个终端后台启动三个服务。数据库可以放在项目目录下；更换端口时同步更新连接地址。同一服务重开时使用原数据库和原密钥，这样先前领出的票仍可使用。

```sh
export PRINTSHOP_KEY="$(python3 -B -c 'import secrets; print(secrets.token_hex(32))')"
python3 -B -m plotter.station --db station.sqlite --port 8311 &
python3 -B -m cutover.requests --db cutover.sqlite --port 8312 --workshop http://127.0.0.1:8310 --station http://127.0.0.1:8311 &
python3 -B -m shop.http --db workshop.sqlite --port 8310 --station http://127.0.0.1:8311 --cutover http://127.0.0.1:8312 &
```

看到三个监听地址后运行 `python3 -B initialize.py seed --workshop http://127.0.0.1:8310`。初始化只补缺失样例。示例 `sample-basic` 可以直接校样和冻结。三个服务绑定 IPv4 回环地址，面向同一台工坊主机。本机服务之间的装纸、画票和换稿载荷带用途绑定的签名。

## HTTP 接口

POST 请求使用 JSON 对象。GET 参数位于查询字符串。`job_id`、`revision_id`、`number`、`version` 为正整数，`draft_key`、`sheet_id`、`change_id` 为非空字串。画步的输入形如 `{"edge":[[0,0],[1,0]],"color":"蓝"}`。端点必须是相邻整数格点，可反向输入；颜色为 `蓝`、`黄` 或 `红`。冻结画步带 `position`，从 0 起编号。`layers` 按规范边排序，每条边的 `colors` 由底到面排列。同色重复层保留。空稿返回 `empty: true` 及空列表，也可以冻结、装纸并交件。

| 服务 | 路由 | 输入和结果 |
| --- | --- | --- |
| 工坊 | `POST /proof` | `draft_key`、`steps`。校验完全部画步后保存新版本及校样。 |
| 工坊 | `GET /proof` | `draft_key`，可选 `version`。返回校样和 `current`。 |
| 工坊 | `GET /drafts` | 返回各草稿最新版本的键和版本号。 |
| 工坊 | `POST /samples` | `samples` 列表，每项含 `draft_key`、`steps`。返回本次新建和保留的键。 |
| 工坊 | `POST /freeze` | `draft_key`、`version`。返回冻结稿及完整画序。重复冻结当前校样复领同稿。 |
| 工坊 | `GET /revision` | `revision_id`。读取原冻结稿。 |
| 工坊 | `POST /open` | `revision_id`、`sheet_id`。返回作业卡。`mounted` 为假时纸卡绑定已经保存，后续领步或换稿会重试装纸。 |
| 工坊 | `POST /next` | `job_id`。返回 `issued` 和完整 `ticket`，或 `complete`，或 `pending`。已领未画可复领原票。 |
| 描线台 | `POST /draw` | `job_id` 和 `/next` 返回的完整 `ticket`。返回原回执、实际受理序和稿源。重复执行已落纸票复领首执。 |
| 描线台 | `GET /receipt` | `job_id`、`ticket_id`。只读核回实际原执。 |
| 描线台 | `GET /view` | `job_id`。读取同一台侧视图中的有效稿、下一画步、逐边层序和实画顺序。 |
| 换稿 | `POST /change` | `change_id`、`job_id`、`target_revision_id`。返回 `accepted`、`rejected` 或 `pending`。同号同参可续办，异参冲突。 |
| 换稿 | `GET /change_status` | `change_id`。核回原裁决或返回 `pending`。查询只核回结果，未送达的申请可以按原号重提。 |
| 工坊 | `POST /seal` | `job_id`。返回固定封件，或在未查实期间返回 `pending`。未完成时返回业务错误。 |
| 工坊 | `GET /read` | `number`。读取冻结成果，包括有效冻结稿、逐边完整色层及按实画顺序记录的出处。 |

换稿以台侧受理时的纸面为准。每条边实画层序都须是目标该边层序的前缀，获准后按目标原画序补缺层。先落纸的旧步参与核定。换稿成立后，未落纸旧票拒绝首次执行，已落纸旧票仍可核回。目标与纸面不相容时返回 `rejected` 和 `incompatible_surface`，原稿可以继续。已完成的卡不能再发起新换稿；画完若恰好先于台侧裁决，台侧记录 `job_complete` 拒绝。每张卡同时至多有一个未决申请，不同卡独立办理。

请求形状、非法边或颜色等输入失败为 HTTP 400。未知稿、校样、卡、票、回执、换稿号或封件为 404。旧校样、重复占纸、错纸、失效画步、未完成交件和同号异参为 409。错误正文为 `{"error":"错误标识"}`。上游连接失败在需要事实才能继续的入口返回 503，未知换稿结局则呈现业务状态 `pending`。装纸、落纸与换稿各自提交，画步回包丢失后可按票查询，裁决回包丢失后可按换稿号查询。交件前按实际纸面逐边完整比较，封件后始终按原号返回同一成果。
