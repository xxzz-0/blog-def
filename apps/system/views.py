from rest_framework import viewsets, permissions
from rest_framework.response import Response
from rest_framework import status
from .models import Setting
from .serializers import SettingSerializer, SimpleSettingSerializer, SettingUpdateSerializer
import logging

logger = logging.getLogger('apps.system')


class SettingViewSet(viewsets.ModelViewSet):
    """系统设置视图集"""
    queryset = Setting.objects.all()
    serializer_class = SettingSerializer
    
    def get_permissions(self):
        """根据请求方法动态设置权限"""
        if self.action in ['list', 'retrieve']:
            # 允许所有用户（包括匿名）获取设置信息
            return []
        # 其他操作（创建、更新、删除）需要管理员权限
        return [permissions.IsAdminUser()]

    def get_serializer_class(self):
        if self.action in ['update', 'partial_update']:
            return SettingUpdateSerializer
        return SettingSerializer

    def list(self, request, *args, **kwargs):
        """获取设置列表"""
        try:
            queryset = self.filter_queryset(self.get_queryset())
            
            # 检查用户是否是管理员
            is_admin = request.user.is_staff if request.user.is_authenticated else False
            
            if is_admin:
                # 管理员返回所有设置
                serializer = SettingSerializer(queryset, many=True)
                settings_dict = {}
                for setting in serializer.data:
                    settings_dict[setting['key']] = setting['value']
            else:
                # 普通用户只返回非敏感的公开设置
                # 定义非敏感的设置键列表
                public_keys = [
                    'site_name', 'site_subtitle', 'site_description',
                    'allow_comments', 'allow_registration', 'email_verification_required',
                    'contact_email', 'contact_phone', 'copyright'
                ]
                # 过滤查询集，只包含公开设置
                public_queryset = queryset.filter(key__in=public_keys)
                serializer = SimpleSettingSerializer(public_queryset, many=True)
                settings_dict = {}
                for setting in serializer.data:
                    settings_dict[setting['key']] = setting['value']
            
            return Response({
                "code": 200,
                "msg": "success",
                "data": settings_dict
            }, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"获取设置列表失败: {str(e)}", exc_info=True)
            return Response({
                "code": 500,
                "msg": "获取设置列表失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def retrieve(self, request, *args, **kwargs):
        """获取单个设置"""
        try:
            instance = self.get_object()
            serializer = self.get_serializer(instance)
            return Response({
                "code": 200,
                "msg": "success",
                "data": serializer.data
            }, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"获取设置失败: {str(e)}", exc_info=True)
            return Response({
                "code": 500,
                "msg": "获取设置失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def create(self, request, *args, **kwargs):
        """创建设置"""
        try:
            # 检查设置是否已存在
            key = request.data.get('key')
            if key:
                existing_setting = Setting.objects.filter(key=key).first()
                if existing_setting:
                    # 如果设置已存在，更新它
                    serializer = SettingUpdateSerializer(existing_setting, data=request.data, partial=True)
                    serializer.is_valid(raise_exception=True)
                    serializer.save()
                    return Response({
                        "code": 200,
                        "msg": "设置更新成功",
                        "data": serializer.data
                    }, status=status.HTTP_200_OK)
            
            # 创建设置
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            self.perform_create(serializer)
            return Response({
                "code": 200,
                "msg": "设置创建成功",
                "data": serializer.data
            }, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"创建设置失败: {str(e)}", exc_info=True)
            return Response({
                "code": 500,
                "msg": "创建设置失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def update(self, request, *args, **kwargs):
        """更新设置"""
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            serializer.is_valid(raise_exception=True)
            self.perform_update(serializer)
            return Response({
                "code": 200,
                "msg": "设置更新成功",
                "data": serializer.data
            }, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"更新设置失败: {str(e)}", exc_info=True)
            return Response({
                "code": 500,
                "msg": "更新设置失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def destroy(self, request, *args, **kwargs):
        """删除设置"""
        try:
            instance = self.get_object()
            self.perform_destroy(instance)
            return Response({
                "code": 200,
                "msg": "设置删除成功",
                "data": None
            }, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"删除设置失败: {str(e)}", exc_info=True)
            return Response({
                "code": 500,
                "msg": "删除设置失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
