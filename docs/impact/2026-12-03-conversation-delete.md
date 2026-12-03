# 2026-12-03 会话删除与清空、新建对话清空残留图片

## 一、需求

1. 会话列表页不能删除历史会话，也没有一键清空全部。
2. 新建对话后，上一轮选好但没发的图片还留在发送窗口，应清空。这是 bug。

## 二、影响分析（AGENTS.md §7）

### 改动文件

- `backend/app/services/conversation_service.py`：新增 `delete_conversation`（返回 thread_id）、`clear_conversations`（返回 thread_id 列表）。消息与 run 靠外键 `ondelete=CASCADE` 一并删。
- `backend/app/services/graph_service.py`：新增 `drop_thread(thread_id)`，探测 `adelete_thread`/`delete_thread` 清理 checkpointer 断点，失败只 warning。
- `backend/app/api/v1/endpoints/conversations.py`：新增 `DELETE /conversations/{id}` 与 `DELETE /conversations`，删后清理对应 thread 断点。
- `frontend/src/api/index.ts`：`chatApi.remove` / `chatApi.clear`。
- `frontend/src/components/AppIcon.vue`：新增 `trash` 图标。
- `frontend/src/views/ChatView.vue`：`newConversation` 清 `clearImages/input/progress/streamingText`；新增 `deleteConversation` / `clearAllConversations`；桌面 rail 与移动抽屉的会话项加删除按钮、头部加清空按钮（`window.confirm` 二次确认）。

### 公共方法依赖

`conversation_service.get_conversation`、`chat` 仓储、`GraphService.drop_thread`。

### 受影响旧模块

会话列表/详情/消息；checkpointer（仅清理 orphan 断点，不改读写路径）；ChatView 渲染。

### 权限与数据范围

`DELETE` 两端点都经 `current_user`，只删 `user_id` 匹配的会话；删别人的会话走 `get_conversation` 抛 404，不泄露存在性。

### 回归用例

`test_conversation_image_and_title`（新增 3：删单个、清空只清自己、删他人 404）、`ChatView.spec`（新增 4：新建清残留图、删单个、取消不删、清空），`test_frontend_types`。

## 三、边界

- 断点清理是尽力而为：删会话已提交，断点清不掉只是占空间，不影响正确性（同 thread_id 不会复用）。
- 清空是硬删除，不可恢复，故前端加了 confirm。当前无软删除/回收站。
- 新建对话的图片残留根因：`newConversation` 之前只重置 id/messages/confirmation，没有重置 `imageFiles/imagePreviews` 与输入框。
