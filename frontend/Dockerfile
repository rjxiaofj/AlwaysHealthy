# 前端独立静态容器。只产出纯静态文件，用 serve 托管，不引入 Nginx。
# 构建上下文是仓库根目录，与后端一致。

FROM node:22-alpine AS build

WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./

# 后端源在构建时写进产物。跨端口部署必须指到后端容器映射到宿主机的地址，
# 留空则回落到同源 /api/v1（同源方案已废弃，这里默认给 8086）
ARG VITE_API_ORIGIN=http://127.0.0.1:8086
ENV VITE_API_ORIGIN=${VITE_API_ORIGIN}
RUN npm run build

FROM node:22-alpine

RUN npm i -g serve@14
WORKDIR /app
COPY --from=build /app/dist ./dist

EXPOSE 8085
# -s 开启 SPA 回退，前端路由刷新不会 404
CMD ["serve", "-s", "dist", "-l", "8085"]
