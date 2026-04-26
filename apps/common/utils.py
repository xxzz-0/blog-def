from apps.common.models import SensitiveWord


def check_sensitive_words(content):
    """
    检测内容中是否包含违规词
    :param content: 要检测的内容
    :return: (是否包含违规词, 违规词列表)
    """
    if not content:
        return False, []
    
    # 获取所有违规词
    sensitive_words = SensitiveWord.objects.filter(is_delete=False).values_list('word', flat=True)
    
    found_words = []
    for word in sensitive_words:
        if word in content:
            found_words.append(word)
    
    return len(found_words) > 0, found_words