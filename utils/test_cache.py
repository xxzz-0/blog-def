"""测试专用缓存后端：LocMemCache + delete_pattern

django-redis 的 delete_pattern 在测试环境（LocMemCache）上不存在，
文章/分类等视图直接调用会 AttributeError。这里补一个通配删除实现，
让无 Redis 的测试环境行为与生产一致。
"""
import fnmatch

from django.core.cache.backends.locmem import LocMemCache


class PatternLocMemCache(LocMemCache):
    def delete_pattern(self, pattern, version=None):
        # 与 django-redis 语义对齐：先对 pattern 做同样的 make_key 变换
        # （加上 KEY_PREFIX 和 version 前缀），再对已存的 key 做通配匹配
        full_pattern = self.make_key(pattern, version=version)
        count = 0
        for key in list(self._cache.keys()):
            if fnmatch.fnmatch(key, full_pattern):
                self._cache.pop(key, None)
                self._expire_info.pop(key, None)
                count += 1
        return count
