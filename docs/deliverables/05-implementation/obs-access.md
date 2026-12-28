# 第 15 组｜开发环境 OBS 配置

两组共用华北-北京四的私有桶。按组将下方三项注入后端或 ETL 的运行环境，替换原值，不要同时加载两段。[一期模板](phase-1.env.example) 默认展示 A 组，不会自动部署。其他组别变量按[公共约定](etl-release-contract.md)设置。

## A 组（APP_GROUP=a）

```env
OBS_ENDPOINT=https://obs.cn-north-4.myhuaweicloud.com
OBS_BUCKET=soff-team15-data
OBS_PREFIX=dev/a/
```

## B 组（APP_GROUP=b）

```env
OBS_ENDPOINT=https://obs.cn-north-4.myhuaweicloud.com
OBS_BUCKET=soff-team15-data
OBS_PREFIX=dev/b/
```

对象键示例：`dev/a/imports/sample.json`、`dev/b/imports/sample.json`。前缀保留末尾斜杠。前缀只区分路径，不能代替权限控制。各组应使用受限运行身份，仅授权本组前缀；不要将凭据放入前端、仓库或日志。

## 上传验证

使用同一华为云控制台账号，分别向 `dev/a/` 和 `dev/b/` 上传同名的 24 字节无业务数据文件。控制台显示成功 2 个、失败 0 个。两份回读内容的 SHA-256 均与原文件一致。已删除两个测试对象，复查两处列表均为空。

这次只验证了控制台账号。上线前还需分别用 A、B 服务实际运行身份在本组前缀上传、回读、校验并清理测试对象，确认跨组访问受限；本次未验证 ECS 自动上传或备份。
