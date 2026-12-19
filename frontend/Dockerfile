# 前端独立静态容器。全部产物都是纯静态文件，用 serve 托管，不引入 Nginx。
# 构建上下文是仓库根目录，与后端一致。

FROM node:22-alpine AS build

WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./

# 后端源在构建时写进产物。跨端口部署必须指到后端容器映射到宿主机的地址，
# 留空则回落到同源 /api/v1（同源方案已废弃，这里默认给 8087）
ARG VITE_API_ORIGIN=http://127.0.0.1:8087
ENV VITE_API_ORIGIN=${VITE_API_ORIGIN}

# 出两份产物：
#   dist       —— 用户端门户（不带 /admin 路由，管理员入口不出现）
#   dist-admin —— 管理员独立门户（只带 /admin 与 /login，用户端页面物理上不存在）
# VITE_PORTAL 值烧进各自的 bundle，所以这两份必须分别构建，不能共用一次产物。
RUN VITE_PORTAL=user npx vite build && VITE_PORTAL=admin npx vite build --outDir dist-admin

FROM node:22-alpine

RUN npm i -g serve@14
WORKDIR /app
COPY --from=build /app/dist ./dist
COPY --from=build /app/dist-admin ./dist-admin

# 静态产物以非 root 用户托管
RUN addgroup -S appuser && adduser -S -G appuser appuser && chown -R appuser:appuser /app
USER appuser

# 8085 用户端，8086 管理员端（两个门户互相独立，各自 SPA 回退）
EXPOSE 8085 8086
# -s 开启 SPA 回退，前端路由刷新不会 404。
# 两个 serve 进程并行跑；任一退出就用 trap 收掉另一个，让容器状态和单进程时一样
CMD ["sh", "-c", "serve -s dist -l 8085 & P1=$!; serve -s dist-admin -l 8086 & P2=$!; trap 'kill $P1 $P2 2>/dev/null' TERM INT; wait $P1 $P2"]
