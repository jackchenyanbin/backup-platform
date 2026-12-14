# 合并平台（AIDBM 备份灾备 + 组件部署，单端口 8765）—— Docker 镜像
# 构建：docker build -t pgdeploy-platform:3.13.0 .
# 运行：docker run -d -p 8765:8765 -v $(pwd)/data:/app/data pgdeploy-platform:3.13.0
# 编排：docker compose up -d   （见 docker-compose.yml）
#
# 基础镜像与 aidbm 上游一致（python:3.11-slim-bookworm）：dmPython 仅 cp311
# 预编译 C 扩展；3.14 下部分依赖无 wheel 会构建失败（上游已实测）。
# 镜像烘焙全部 Python 依赖 + JRE + drivers/ JDBC jar + tools/ 备份工具链，
# 运行时零联网；任务库/备份/日志/离线包持久化到 /app/data 挂载卷。
# 非运行时文件（docs 设计文档/截图/日志/测试/构建产物）由 .dockerignore 排除。
FROM python:3.11-slim-bookworm

LABEL org.opencontainers.image.title="pgdeploy+aidbm" \
      org.opencontainers.image.version="3.13.0" \
      org.opencontainers.image.description="组件部署 + 备份灾备合并平台（离线运行）"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai \
    PG_DEPLOY_HOST=0.0.0.0 \
    WEB_PORT=8765

# tzdata 时区；default-jre-headless 供 JDBC 可选兜底；gzip/zstd 备份产物压缩；
# postgresql-client 供 PG 与平台同机（容器部署）场景；perl/libdbi/libdbd-mysql
# 与 libaio/libnuma 供烘焙备份工具链；mt-st/mtx/lsscsi/sg3-utils 磁带库场景。
# apt 源直连 deb.debian.org（上游实测 aliyun/清华镜像签名失败/403，勿替换）。
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       default-jre-headless \
       tzdata \
       gzip \
       zstd \
       libaio1 \
       libnuma1 \
       perl \
       libdbi-perl \
       libdbd-mysql-perl \
       postgresql-client \
       mt-st \
       mtx \
       lsscsi \
       sg3-utils \
    && ln -fs /usr/share/zoneinfo/$TZ /etc/localtime \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 先装依赖（利用层缓存）：根 requirements 过滤 pywebview（桌面专用，headless
# 容器无意义且拖入 GUI 依赖）；aidbm requirements 含 JDBC 兜底与同步驱动。
COPY requirements.txt ./
COPY aidbm/requirements.txt ./aidbm-requirements.txt
RUN grep -v -i 'pywebview' requirements.txt > /tmp/req-deploy.txt \
    && pip install --no-cache-dir --retries 10 --timeout 60 \
       -r /tmp/req-deploy.txt -r aidbm-requirements.txt \
    && rm -f /tmp/req-deploy.txt aidbm-requirements.txt

# 部署侧运行时（Web 服务 + 组件部署引擎 + CLI）
COPY server/ ./server/
COPY deploykit/ ./deploykit/
COPY pgdeploy/ ./pgdeploy/
COPY main.py patroni_ha.py ./

# AIDBM 运行时（对齐上游 Dockerfile 清单；dist/ agent 二进制本仓库不含，
# 缺包时上游返回结构化提示而非 500）
COPY aidbm/app.py aidbm/run.py aidbm/init_db.py aidbm/config.py aidbm/auth.py aidbm/start.sh ./aidbm/
COPY aidbm/core/ ./aidbm/core/
COPY aidbm/api/ ./aidbm/api/
COPY aidbm/static/ ./aidbm/static/
COPY aidbm/templates/ ./aidbm/templates/
COPY aidbm/drivers/ ./aidbm/drivers/
COPY aidbm/tools/ ./aidbm/tools/
COPY aidbm/skills/ ./aidbm/skills/

# 达梦原生驱动 dmPython（cp311 C 扩展）+ libdmdpi 运行库：布局复刻上游
COPY aidbm/dm-driver/lib/ /app/lib/
COPY aidbm/dm-driver/dmPython/ /opt/dm_pyext/

# 烘焙工具目录（未跑 docker_prep_tools.sh 时仅 .keep，纯应用镜像模式）
COPY aidbm/.docker-bake/ /

# 工具链入 PATH：git 落地丢 +x 位必须显式 chmod；libjemalloc 供 redis-cli
RUN chmod -R 0755 /app/aidbm/tools/redis-cli /app/aidbm/tools/mongodb/bin 2>/dev/null || true \
 && ln -sf /app/aidbm/tools/mongodb/bin/mongodump /usr/local/bin/mongodump \
 && ln -sf /app/aidbm/tools/mongodb/bin/mongorestore /usr/local/bin/mongorestore \
 && ln -sf /app/aidbm/tools/redis-cli /usr/local/bin/redis-cli \
 && cp -f /app/aidbm/tools/libjemalloc.so.1 /usr/local/lib/ 2>/dev/null || true \
 && ldconfig \
 && mkdir -p /app/data

ENV LD_LIBRARY_PATH="/app/lib" \
    PYTHONPATH="/opt/dm_pyext"

VOLUME ["/app/data"]
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8765/login',timeout=4).status==200 else 1)" || exit 1

CMD ["python", "server/app.py"]