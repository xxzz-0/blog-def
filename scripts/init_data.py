#!/usr/bin/env python
import os
import sys
import django

def main():
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, base_dir)
    
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'blog_project.settings')
    
    import django
    django.setup()

    from django.contrib.auth import get_user_model
    from apps.article.models import Category
    from apps.common.models import SensitiveWord

    User = get_user_model()

    print("=" * 50)
    print("开始初始化数据...")
    print("=" * 50)

    # 1. 创建超级用户
    print("\n[1/3] 创建超级用户...")
    admin_phone = "13800138000"
    admin_nickname = "管理员"
    admin_password = "admin123456"

    if not User.objects.filter(phone=admin_phone).exists():
        admin = User.objects.create_superuser(
            phone=admin_phone,
            nickname=admin_nickname,
            password=admin_password,
            email="admin@example.com"
        )
        admin.is_staff = True
        admin.is_superuser = True
        admin.save()
        print(f"  ✅ 超级用户创建成功!")
        print(f"     手机号: {admin_phone}")
        print(f"     昵称: {admin_nickname}")
        print(f"     密码: {admin_password}")
    else:
        print(f"  ⚠️  超级用户已存在 (手机号: {admin_phone})")

    # 2. 创建10个分类
    print("\n[2/3] 创建10个文章分类...")
    categories_data = [
        {"name": "Python", "sort": 1},
        {"name": "Django", "sort": 2},
        {"name": "JavaScript", "sort": 3},
        {"name": "Vue.js", "sort": 4},
        {"name": "React", "sort": 5},
        {"name": "Linux", "sort": 6},
        {"name": "Docker", "sort": 7},
        {"name": "数据库", "sort": 8},
        {"name": "运维", "sort": 9},
        {"name": "其他", "sort": 10},
    ]

    created_categories = []
    for cat_data in categories_data:
        cat, created = Category.objects.get_or_create(
            name=cat_data["name"],
            defaults={"sort": cat_data["sort"]}
        )
        if created:
            created_categories.append(cat.name)
            print(f"  ✅ 创建分类: {cat.name}")
        else:
            print(f"  ⚠️  分类已存在: {cat.name}")

    # 3. 创建100个中英文违禁词
    print("\n[3/3] 创建100个中英文违禁词...")
    sensitive_words = [
        # 英文违禁词 (25个)
        "spam", "hate", "violence", "abuse", "fraud",
        "scam", "phishing", "malware", "virus", "hack",
        "drugs", "weapon", "terrorist", "extremist", "racist",
        "sexist", "bully", "threat", "harassment", "defamation",
        "copyright", "pirated", "counterfeit", "smuggled", "illegal",

        # 中文违禁词 (25个)
        "赌博", "色情", "暴力", "恐怖", "诈骗",
        "毒品", "武器", "仇恨", "诽谤", "威胁",
        "骚扰", "侮辱", "造谣", "虚假", "走私",
        "盗版", "贩毒", "抢劫", "盗窃", "腐败",
        "贿赂", "洗钱", "偷税", "漏税", "黑市",

        # 混合违禁词 (25个)
        "xxx123", "free-money", "win-prize", "click-here", "get-rich-quick",
        "lottery-scam", "nigerian-prince", "bitcoin-scam", "fake-aviator", "money-mule",
        "网络赌博", "网络诈骗", "网络洗钱", "网络传销", "网络色情",
        "网络暴力", "网络诽谤", "网络攻击", "网络病毒", "网络木马",
        "激情视频", "一夜暴富", "代开发票", "假冒伪劣", "违禁物品",

        # 变体/组合违禁词 (25个)
        "porn+18", "adult+content", "xxx+adult", "drug+dealer", "weapon+shop",
        "casino+online", "bet+illegal", "hate+speech", "spam+mail", "scam+alert",
        "网赌平台", "网贷陷阱", "套路贷", "校园贷", "高利贷",
        "虚假广告", "非法集资", "传销组织", "邪教宣传", "分裂国家",
        "煽动颠覆", "军事机密", "间谍活动", "跨国犯罪", "有组织犯罪",
    ]

    created_words = []
    for word in sensitive_words:
        obj, created = SensitiveWord.objects.get_or_create(word=word)
        if created:
            created_words.append(word)

    print(f"  ✅ 成功创建 {len(created_words)} 个违禁词")

    # 打印完整违禁词列表
    print("\n  违禁词列表 (共{}个):".format(len(sensitive_words)))
    for i, word in enumerate(sensitive_words, 1):
        print(f"    {i:3d}. {word}")

    print("\n" + "=" * 50)
    print("初始化完成!")
    print("=" * 50)
    print(f"\n超级用户登录信息:")
    print(f"  手机号: {admin_phone}")
    print(f"  密码: {admin_password}")

if __name__ == '__main__':
    main()
