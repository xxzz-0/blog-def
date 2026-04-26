from rest_framework import serializers

class BaseModelSerializer(serializers.ModelSerializer):
    """所有序列化器的基类，封装通用逻辑"""
    # 格式化时间字段（前端友好）
    created_at = serializers.DateTimeField(format="%Y-%m-%d %H:%M:%S", read_only=True)
    updated_at = serializers.DateTimeField(format="%Y-%m-%d %H:%M:%S", read_only=True)

    class Meta:
        # 所有模型通用字段
        fields = ["id", "created_at", "updated_at"]
        # 通用只读字段
        read_only_fields = ["id", "created_at", "updated_at"]
        # 通用样式/权限配置
        extra_kwargs = {
            "id": {"style": {"input_type": "hidden"}},  # 隐藏ID输入框
            "created_at": {"label": "创建时间"},
            "updated_at": {"label": "更新时间"}
        }