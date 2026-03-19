/**
 * PM2 Ecosystem Config — Leia Orchestrator v2.1
 *
 * 用法：
 *   cd /data/leia-v2
 *   source ~/.bashrc && pm2 start ecosystem.config.js
 *   pm2 save          # 持久化进程列表
 *   pm2 startup       # 生成开机自启脚本（按提示执行输出的命令）
 *
 * 日常运维：
 *   pm2 status        # 查看状态
 *   pm2 logs leia-api # 实时日志
 *   pm2 restart leia-api
 */
const DASHSCOPE_API_KEY = process.env.DASHSCOPE_API_KEY || '';

module.exports = {
  apps: [
    {
      name: 'leia-api',
      script: '/usr/bin/python3',
      args: 'leia_api_server.py',
      cwd: '/data/leia-v2',
      interpreter: 'none',
      watch: false,
      autorestart: true,
      max_restarts: 10,
      restart_delay: 5000,   // 崩溃后 5s 重启
      min_uptime: '10s',
      exp_backoff_restart_delay: 100,
      env: {
        LEIA_API_PORT: '8088',
        REDIS_HOST: 'localhost',
        MINIO_ENDPOINT: 'localhost:9000',
        MINIO_ACCESS_KEY: 'minioadmin',
        MINIO_SECRET_KEY: 'minioadmin123',
        DASHSCOPE_API_KEY: DASHSCOPE_API_KEY,
        LEIA_IDLE_TIMEOUT: process.env.LEIA_IDLE_TIMEOUT || '300',
        LEIA_IDLE_CHECK_INTERVAL: '60',
      },
      log_file: '/data/leia-v2/logs/leia-api.log',
      error_file: '/data/leia-v2/logs/leia-api-error.log',
      time: true,
    },
  ],
};
