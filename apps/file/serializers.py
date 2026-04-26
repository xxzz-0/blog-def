from rest_framework import serializers
from .models import Image
from django.utils import timezone
import os
from PIL import Image as PILImage
from io import BytesIO


class ImageSerializer(serializers.ModelSerializer):
    """图片管理序列化器"""
    image_url = serializers.SerializerMethodField()
    category_display = serializers.SerializerMethodField()

    class Meta:
        model = Image
        fields = [
            'id', 'image', 'image_url', 'name', 'category', 'category_display',
            'size', 'width', 'height', 'file_type', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'size', 'width', 'height', 'file_type']

    def get_image_url(self, obj):
        """获取图片的完整URL"""
        if obj.image:
            return self.context['request'].build_absolute_uri(obj.image.url)
        return None

    def get_category_display(self, obj):
        """获取图片分类的显示名称"""
        return obj.get_category_display()

    def create(self, validated_data):
        """创建图片记录，自动计算图片的大小、宽度、高度和文件类型"""
        image = validated_data['image']
        
        # 计算图片大小
        validated_data['size'] = image.size
        
        # 计算图片宽度和高度
        try:
            img = PILImage.open(image)
            validated_data['width'], validated_data['height'] = img.size
        except Exception:
            validated_data['width'] = 0
            validated_data['height'] = 0
        
        # 获取文件类型
        validated_data['file_type'] = image.content_type
        
        # 保存图片
        return super().create(validated_data)