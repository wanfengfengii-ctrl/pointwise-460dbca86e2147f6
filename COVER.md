# 带片交件

台手用描线台登记装摘和实交，交件员用工坊办理交单并签封件。两端继续使用各自的库。沿 README.md 办完原制卡后，已画完且未封件的原纸可进入带片交件。护片以实物编号区分，同款的 X 与 Y 是两片不同的实物。本次办理针对一张纸和它的一张带片交单。

## 办理入口

POST 使用 JSON 对象，GET 从查询字符串取值。`job_id` 为正整数，`cover_id`、`op_id`、`handover_id` 为非空字符串。`sheet_id` 是原作业绑定的纸号。新增办理成功返回 HTTP 200，待核或待办返回 HTTP 202 和 `{"status":"pending"}`。改参、失格或串卡返回 409，未知引用返回 404，格式错误返回 400。错误正文沿用 `{"error":"错误标识"}`。依赖方无法确认交单或实交时，带片交单和带片封件可待核。

| 服务 | 路由 | 参数与回件 |
| --- | --- | --- |
| 描线台 | `POST /cover/mount` | `job_id`、`op_id`、`cover_id`。装片原执含 `status: "mounted"`、`job_id`、`sheet_id`、`cover_id`、`op_id`。已有一片时须先摘片才可首次装片。 |
| 描线台 | `POST /cover/remove` | `job_id`、`op_id`。摘片原执含 `status: "removed"`、`job_id`、`sheet_id`、`cover_id`、`op_id`，片号是实摘的护片。 |
| 工坊 | `POST /cover/handover` | `job_id`、`handover_id`、`cover_id`。受理回件含 `status: "accepted"`、`job_id`、`sheet_id`、`handover_id`、`cover_id`、`policy`。 |
| 工坊 | `GET /cover/handover` | `handover_id`。已知受理且未交出时回受理内容。核实已交出时沿用其字段，`status` 为 `"taken"`，并带 `take_receipt`。结局未明时返 202。 |
| 描线台 | `POST /cover/take` | `job_id`、`handover_id`、`op_id`。实交首执含 `status: "taken"`、`job_id`、`sheet_id`、`handover_id`、`cover_id`、`op_id`、`mount_receipt`。其中 `mount_receipt` 是实际交出时有效的完整装片原执。 |
| 描线台 | `GET /cover/operation` | `job_id`、`op_id`。查装片、摘片或实交的原执。 |

`policy` 为全工坊统一公布的 `locked` 或 `demonstration`，实现其中一种即可。交单受理时，纸上须装着指定护片。受理后工坊停机也可在描线台凭该单办理。锁装口径在受理后拒绝摘片。可演示口径允许摘片，欠片时实交待办，且交单有效期间只许装回指定的原片。实交成功后拒绝首次装摘及另一笔首次实交。重投成功的原号原参仍返回当时的原件，装片回件也不随摘装而改写。待办可用原号原参重提。两个 GET 入口只读。

## 封件

工坊沿 `POST /seal` 收 `job_id`。带片交单待核或未核齐实际交出时应返回 202，不能按普通卡先签。一旦核齐原实画和同卡同单实交，沿原格式签封件，并增加完整 `take_receipt`。`GET /read` 和重复封件都返回同一份固定成果。已完成普通封件的卡失去首次装摘与开带片交单的资格。旧封件及原普通流程照常。

## 一张蓝边纸的请求样例

用 `POST /proof` 录入 `{"draft_key":"cover-sample","steps":[{"edge":[[0,0],[1,0]],"color":"蓝"}]}`，沿原入口冻结、开纸 P、领步和描线。若作业号为 1，以 `{"job_id":1,"op_id":"mount-a","cover_id":"X"}` 装片，再以 `{"job_id":1,"handover_id":"delivery-p","cover_id":"X"}` 办单。受理后直接签封件应等待实交。以 `{"job_id":1,"op_id":"remove-a"}` 请求摘片。锁装时应被拒，实交应据 `mount-a`。可演示时摘片应成功，随后用 `{"job_id":1,"handover_id":"delivery-p","op_id":"take-p"}` 请求实交返回 202。试装 Y 应冲突，另用 `mount-b` 装回 X 后，原参重提实交应依据 `mount-b`。在实交成功响应丢失后以同号同参重提，取回原首执，复领不产生第二次交出。封件的 `sources` 应保留蓝边实画原执，`take_receipt` 应等于台侧首执。

`python3 -B cover_fixture.py smoke` 用样例蓝边走普通流程，并在同库重开后查原件。`CoverCase` 复用原 HTTP 测试夹具，`http_json` 保留实际响应状态。`response_relay` 可用原 `Relay.arm` 在请求送达之前或源端响应之后丢弃回包，状态断言直接请求业务服务。`restart_station` 和继承的 `restart_workshop` 均沿用原库。运行清单的启动入口会在回环地址开启一组独立样例服务并打印地址，`GET /drafts` 用于就绪检查。
