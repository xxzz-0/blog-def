from rest_framework import serializers
from .models import Setting


class SettingSerializer(serializers.ModelSerializer):
    """系统设置序列化器（管理员使用）"""
    class Meta:
        model = Setting
        fields = ["id", "key", "value", "description", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]


class SimpleSettingSerializer(serializers.ModelSerializer):
    """简单系统设置序列化器（普通用户使用）"""
    class Meta:
        model = Setting
        fields = ["key", "value"]


class SettingUpdateSerializer(serializers.ModelSerializer):
    """系统设置更新序列化器"""
    class Meta:
        model = Setting
        fields = ["value"]
