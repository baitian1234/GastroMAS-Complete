"""Reviewed public directory snapshot for Fujian Children's Hospital."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class PublicDoctor:
    public_id: str
    name: str
    title: str
    profile_url: str
    specialty: str | None


@dataclass(slots=True)
class PublicDepartment:
    code: str
    name: str
    source_url: str
    category: str
    initial_visit_bookable: bool
    doctors: tuple[PublicDoctor, ...]


@dataclass(slots=True)
class PublicHospital:
    name: str
    source_url: str


FUJIAN_CHILDREN_HOSPITAL = PublicHospital(
    name="福建省儿童医院",
    source_url="https://www.haodf.com/hospital/6972159809/keshi/list.html",
)


PUBLIC_DEPARTMENTS = (
    PublicDepartment(
        code="pediatric_general_surgery",
        name="小儿普外科",
        source_url="https://www.haodf.com/hospital/6972159809/keshi/6972061345.html",
        category="儿科",
        initial_visit_bookable=True,
        doctors=(
            PublicDoctor("887533192", "陈杰", "主任医师 副教授", "https://www.haodf.com/doctor/887533192.html", "小儿先天性疾病(肛门闭锁、胆总管囊肿、胆道闭锁、先天性巨结肠，先天性肛门直肠畸形（无肛））、擅长小儿微创外科治疗如腹腔镜阑尾切除术、腹腔镜斜疝高位结扎术、腹腔镜胆道闭锁胆道探查、腹腔镜腹盆腔肿瘤切除等,并且对小儿泌尿外科（如包茎、隐匿阴茎）、新生儿外科疾病（如腹胀、便秘等）的诊治也有较深的了解"),
            PublicDoctor("541752658", "方一凡", "主任医师", "https://www.haodf.com/doctor/541752658.html", "小儿外科微创治疗，主治：胎儿外科咨询，新生儿外科，小儿腹部外科疾病，各类消化道畸形，肿瘤，先天性巨结肠、胆道闭锁、肠闭锁、食道闭锁、肛门直肠畸形，胆总管囊肿、腹腔肿物"),
            PublicDoctor("6964441781", "张建钦", "副主任医师", "https://www.haodf.com/doctor/6964441781.html", "擅长儿童泌尿、生殖系统疾病的综合治疗。如小儿鞘膜积液、腹股沟斜疝、青少年精索静脉曲张的微创治疗；不同手术方式治疗儿童、青少年包茎、包皮过长、隐匿性阴茎、尿道下裂等；对小儿隐睾、睾丸发育不良、阴茎发育不良（小阴茎）等儿童性发育不良疾病的综合性序贯治疗有较丰富经验；对肾积水、重复肾、膀胱输尿管反流、泌尿系统结石、泌尿生殖系统肿瘤等疾病的微创治疗有深入研究；对儿童遗尿症，儿童尿频、尿急综合征等功能性泌尿系统疾病亦有较深造诣。"),
            PublicDoctor("541753077", "林宇", "副主任医师", "https://www.haodf.com/doctor/541753077.html", None),
            PublicDoctor("4117940271", "刘明坤", "副主任医师", "https://www.haodf.com/doctor/4117940271.html", None),
            PublicDoctor("541753386", "张炳", "副主任医师", "https://www.haodf.com/doctor/541753386.html", None),
            PublicDoctor("2088120689", "黄文华", "主治医师", "https://www.haodf.com/doctor/2088120689.html", None),
            PublicDoctor("6964429853", "严磊", "主治医师", "https://www.haodf.com/doctor/6964429853.html", None),
            PublicDoctor("6964463452", "王允金", "主治医师", "https://www.haodf.com/doctor/6964463452.html", None),
            PublicDoctor("6964517474", "张虹", "主治医师", "https://www.haodf.com/doctor/6964517474.html", None),
            PublicDoctor("6964648080", "陈运培", "主治医师", "https://www.haodf.com/doctor/6964648080.html", None),
            PublicDoctor("6964392618", "陈建财", "主治医师", "https://www.haodf.com/doctor/6964392618.html", None),
            PublicDoctor("9032070863", "白建喜", "主治医师", "https://www.haodf.com/doctor/9032070863.html", None),
            PublicDoctor("9032110333", "郑超", "主治医师", "https://www.haodf.com/doctor/9032110333.html", None),
            PublicDoctor("9032198578", "林晟", "主治医师", "https://www.haodf.com/doctor/9032198578.html", None),
            PublicDoctor("9032714171", "何渊彬", "主治医师", "https://www.haodf.com/doctor/9032714171.html", None),
            PublicDoctor("6964434575", "洪俊杰", "医师", "https://www.haodf.com/doctor/6964434575.html", None),
            PublicDoctor("6964442663", "陈飞", "医师", "https://www.haodf.com/doctor/6964442663.html", None),
            PublicDoctor("6964461950", "曾林熠", "医师", "https://www.haodf.com/doctor/6964461950.html", None),
            PublicDoctor("6964480371", "陈志强", "医师", "https://www.haodf.com/doctor/6964480371.html", None),
            PublicDoctor("9031995808", "范建森", "医师", "https://www.haodf.com/doctor/9031995808.html", None),
            PublicDoctor("9032192644", "谢斯琦", "医师", "https://www.haodf.com/doctor/9032192644.html", None),
            PublicDoctor("9032193076", "陈伟明", "医师", "https://www.haodf.com/doctor/9032193076.html", None),
            PublicDoctor("9032242667", "郑伟军", "医师", "https://www.haodf.com/doctor/9032242667.html", None),
        ),
    ),
    PublicDepartment(
        code="pediatrics", name="儿科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972080869.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("75209", "陈同辛", "主任医师 教授", "https://www.haodf.com/doctor/75209.html", None),
            PublicDoctor("6964473336", "陈玉云", "副主任医师", "https://www.haodf.com/doctor/6964473336.html", None),
            PublicDoctor("9032040115", "吴海霖", "副主任医师", "https://www.haodf.com/doctor/9032040115.html", None),
            PublicDoctor("4553653679", "杨勇辉", "主治医师", "https://www.haodf.com/doctor/4553653679.html", None),
            PublicDoctor("6964530614", "庄士豪", "主治医师", "https://www.haodf.com/doctor/6964530614.html", None),
            PublicDoctor("6964541750", "林翊君", "主治医师", "https://www.haodf.com/doctor/6964541750.html", None),
            PublicDoctor("9032047526", "黄丽芳", "主治医师", "https://www.haodf.com/doctor/9032047526.html", None),
            PublicDoctor("9032053702", "魏建行", "主治医师", "https://www.haodf.com/doctor/9032053702.html", None),
            PublicDoctor("9032192709", "肖志斌", "主治医师", "https://www.haodf.com/doctor/9032192709.html", None),
            PublicDoctor("9032670861", "黄思晗", "主治医师", "https://www.haodf.com/doctor/9032670861.html", None),
            PublicDoctor("9032861987", "陈久鹏", "主治医师", "https://www.haodf.com/doctor/9032861987.html", None),
        ),
    ),
    PublicDepartment(
        code="developmental_behavioral_pediatrics", name="发育行为儿科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972109984.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("3390446353", "金志娟", "副主任医师", "https://www.haodf.com/doctor/3390446353.html", None),
            PublicDoctor("9032031299", "黄婷", "医师", "https://www.haodf.com/doctor/9032031299.html", None),
            PublicDoctor("9032061352", "王依萍", "医师", "https://www.haodf.com/doctor/9032061352.html", None),
            PublicDoctor("9032080429", "毛鸿杰", "医师", "https://www.haodf.com/doctor/9032080429.html", None),
            PublicDoctor("9032081474", "陈熔", "医师", "https://www.haodf.com/doctor/9032081474.html", None),
            PublicDoctor("9032383924", "陈鑫", "医师", "https://www.haodf.com/doctor/9032383924.html", None),
        ),
    ),
    PublicDepartment(
        code="heart_center", name="心脏中心", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972090100.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("5178692767", "罗凯", "主治医师 讲师", "https://www.haodf.com/doctor/5178692767.html", None),
            PublicDoctor("132218", "王顺民", "主任医师 教授", "https://www.haodf.com/doctor/132218.html", None),
            PublicDoctor("5563826206", "吉炜", "副主任医师 讲师", "https://www.haodf.com/doctor/5563826206.html", None),
            PublicDoctor("5688848729", "戴望胜", "主治医师", "https://www.haodf.com/doctor/5688848729.html", None),
            PublicDoctor("9032199125", "孙锴鹏", "医师", "https://www.haodf.com/doctor/9032199125.html", None),
        ),
    ),
    PublicDepartment(
        code="pediatric_urology", name="小儿泌尿科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972040663.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("541756849", "崔旭", "副主任医师 讲师", "https://www.haodf.com/doctor/541756849.html", None),
            PublicDoctor("541753969", "陈流", "副主任医师 副教授", "https://www.haodf.com/doctor/541753969.html", None),
            PublicDoctor("9031932039", "陈书申", "主治医师", "https://www.haodf.com/doctor/9031932039.html", None),
            PublicDoctor("6964471419", "许隆耀", "医师", "https://www.haodf.com/doctor/6964471419.html", None),
            PublicDoctor("9032386111", "周馨玉", "护师", "https://www.haodf.com/doctor/9032386111.html", None),
        ),
    ),
    PublicDepartment(
        code="neurosurgery", name="神经外科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972099970.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("287752", "宋云海", "副主任医师", "https://www.haodf.com/doctor/287752.html", None),
            PublicDoctor("544437709", "荆俊杰", "副主任医师 副教授", "https://www.haodf.com/doctor/544437709.html", None),
            PublicDoctor("544446728", "赵清爽", "副主任医师", "https://www.haodf.com/doctor/544446728.html", None),
            PublicDoctor("9032023868", "应建彬", "主治医师", "https://www.haodf.com/doctor/9032023868.html", None),
            PublicDoctor("9032028649", "张桃桃", "医师", "https://www.haodf.com/doctor/9032028649.html", None),
        ),
    ),
    PublicDepartment(
        code="dermatology", name="皮肤科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972039960.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("886965048", "邓丹", "副主任医师 副教授", "https://www.haodf.com/doctor/886965048.html", None),
            PublicDoctor("406778592", "刘晓依", "副主任医师", "https://www.haodf.com/doctor/406778592.html", None),
            PublicDoctor("6964374238", "杨蓓蓓", "主治医师", "https://www.haodf.com/doctor/6964374238.html", None),
            PublicDoctor("9031921915", "关羽", "主治医师", "https://www.haodf.com/doctor/9031921915.html", None),
        ),
    ),
    PublicDepartment(
        code="nephrology_rheumatology_immunology", name="肾脏/风湿免疫科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972015883.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("87264", "余自华", "主任医师 教授", "https://www.haodf.com/doctor/87264.html", None),
            PublicDoctor("4551570015", "赵锋", "副主任医师", "https://www.haodf.com/doctor/4551570015.html", None),
            PublicDoctor("5379542491", "童华娟", "医师", "https://www.haodf.com/doctor/5379542491.html", None),
        ),
    ),
    PublicDepartment(
        code="orthopedics", name="骨科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972050153.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("6964461210", "陈辉", "副主任医师", "https://www.haodf.com/doctor/6964461210.html", None),
            PublicDoctor("9032190649", "郑子兵", "主治医师", "https://www.haodf.com/doctor/9032190649.html", None),
            PublicDoctor("541754257", "林恺楠", "主治医师", "https://www.haodf.com/doctor/541754257.html", None),
        ),
    ),
    PublicDepartment(
        code="rehabilitation", name="康复科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597802111.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("9032110355", "廖丽君", "主治医师", "https://www.haodf.com/doctor/9032110355.html", None),
            PublicDoctor("9032382551", "丁怀利", "主治医师", "https://www.haodf.com/doctor/9032382551.html", None),
            PublicDoctor("9032804003", "卢皓瀚", "主管技师", "https://www.haodf.com/doctor/9032804003.html", None),
        ),
    ),
    PublicDepartment(
        code="neonatal_surgery", name="新生儿外科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597921922.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("4117940271", "刘明坤", "副主任医师", "https://www.haodf.com/doctor/4117940271.html", None),
            PublicDoctor("843157610", "林云峰", "副主任医师", "https://www.haodf.com/doctor/843157610.html", None),
            PublicDoctor("6964484966", "欧阳夏", "医师", "https://www.haodf.com/doctor/6964484966.html", None),
        ),
    ),
    PublicDepartment(
        code="plastic_burn_surgery", name="整形烧伤科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972099833.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("3836898181", "王学明", "副主任医师", "https://www.haodf.com/doctor/3836898181.html", None),
            PublicDoctor("4769049638", "何德荣", "主治医师", "https://www.haodf.com/doctor/4769049638.html", None),
        ),
    ),
    PublicDepartment(
        code="neurology", name="神经内科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597812527.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("174995", "周有峰", "主任医师 副教授", "https://www.haodf.com/doctor/174995.html", None),
            PublicDoctor("6964455134", "胡春辉", "副主任医师", "https://www.haodf.com/doctor/6964455134.html", None),
        ),
    ),
    PublicDepartment(
        code="pediatric_pulmonology", name="小儿呼吸科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972022250.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("14983", "张皓", "主任医师", "https://www.haodf.com/doctor/14983.html", None),
            PublicDoctor("6964410382", "张智楠", "主治医师", "https://www.haodf.com/doctor/6964410382.html", None),
        ),
    ),
    PublicDepartment(code="hematology_oncology", name="血液肿瘤科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597802645.html", category="儿科", initial_visit_bookable=True, doctors=(PublicDoctor("9032670863", "尹伟民", "主诊医师", "https://www.haodf.com/doctor/9032670863.html", None),)),
    PublicDepartment(code="endocrinology_genetics_metabolism", name="内分泌遗传代谢科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597803371.html", category="儿科", initial_visit_bookable=True, doctors=(PublicDoctor("6964434570", "周清", "主治医师", "https://www.haodf.com/doctor/6964434570.html", None),)),
    PublicDepartment(code="allergy_immunology", name="过敏免疫科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597924080.html", category="特色诊疗", initial_visit_bookable=True, doctors=(PublicDoctor("9032801506", "李静晶", "主治医师", "https://www.haodf.com/doctor/9032801506.html", None),)),
    PublicDepartment(code="nursing", name="护理部", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597923857.html", category="特色诊疗", initial_visit_bookable=False, doctors=(PublicDoctor("9032772952", "黄雨珊", "护师", "https://www.haodf.com/doctor/9032772952.html", None),)),
    PublicDepartment(
        code="otolaryngology", name="耳鼻咽喉科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597808272.html", category="其他科室", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("3264863964", "辛渊", "副主任医师", "https://www.haodf.com/doctor/3264863964.html", None),
            PublicDoctor("11989", "焦宇", "主任医师", "https://www.haodf.com/doctor/11989.html", None),
            PublicDoctor("3228899097", "马淑巍", "主治医师", "https://www.haodf.com/doctor/3228899097.html", None),
            PublicDoctor("9032380482", "张秋韵", "主治医师", "https://www.haodf.com/doctor/9032380482.html", None),
            PublicDoctor("9032288386", "游永晶", "医师", "https://www.haodf.com/doctor/9032288386.html", None),
            PublicDoctor("9032381875", "刘馨颖", "康复师", "https://www.haodf.com/doctor/9032381875.html", None),
            PublicDoctor("9032625793", "徐青青", "医师", "https://www.haodf.com/doctor/9032625793.html", None),
        ),
    ),
    PublicDepartment(
        code="ultrasound", name="超声科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597922234.html", category="其他科室", initial_visit_bookable=False,
        doctors=(
            PublicDoctor("4605606625", "张雪华", "主任医师", "https://www.haodf.com/doctor/4605606625.html", None),
            PublicDoctor("9032711703", "黄赛凤", "医师", "https://www.haodf.com/doctor/9032711703.html", None),
            PublicDoctor("9032711778", "滕阅", "医师", "https://www.haodf.com/doctor/9032711778.html", None),
            PublicDoctor("9032711840", "施惠青", "医师", "https://www.haodf.com/doctor/9032711840.html", None),
        ),
    ),
    PublicDepartment(
        code="pediatric_ophthalmology", name="小儿眼科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972062110.html", category="其他科室", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("9032016066", "方成", "主治医师", "https://www.haodf.com/doctor/9032016066.html", None),
            PublicDoctor("9032029810", "沈惠玲", "主治医师", "https://www.haodf.com/doctor/9032029810.html", None),
            PublicDoctor("9031977118", "张婉瑜", "医师", "https://www.haodf.com/doctor/9031977118.html", None),
            PublicDoctor("9032101853", "黄恩纳", "医师", "https://www.haodf.com/doctor/9032101853.html", None),
        ),
    ),
    PublicDepartment(
        code="stomatology", name="口腔科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972080898.html", category="其他科室", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("9032001488", "王松", "主治医师", "https://www.haodf.com/doctor/9032001488.html", None),
            PublicDoctor("9032190218", "徐柳芳", "医师", "https://www.haodf.com/doctor/9032190218.html", None),
            PublicDoctor("9031957151", "孙丽君", "主任医师", "https://www.haodf.com/doctor/9031957151.html", None),
        ),
    ),
    PublicDepartment(code="laboratory_medicine", name="检验科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597921574.html", category="其他科室", initial_visit_bookable=False, doctors=(PublicDoctor("9032674742", "詹志嵩", "检验技师", "https://www.haodf.com/doctor/9032674742.html", None), PublicDoctor("9032718061", "骆飞", "医师", "https://www.haodf.com/doctor/9032718061.html", None))),
    PublicDepartment(code="traditional_chinese_medicine", name="中医科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597802168.html", category="其他科室", initial_visit_bookable=True, doctors=(PublicDoctor("9032110657", "胡剑云", "医师", "https://www.haodf.com/doctor/9032110657.html", None), PublicDoctor("9032860864", "黄涛", "医师", "https://www.haodf.com/doctor/9032860864.html", None))),
    PublicDepartment(code="radiology", name="放射科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597921069.html", category="其他科室", initial_visit_bookable=False, doctors=(PublicDoctor("873275841", "方如旗", "副主任医师 副教授", "https://www.haodf.com/doctor/873275841.html", None),)),
    PublicDepartment(code="radiotherapy", name="放疗科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597804715.html", category="其他科室", initial_visit_bookable=False, doctors=(PublicDoctor("9032169990", "林曦瑾", "医师", "https://www.haodf.com/doctor/9032169990.html", None),)),
    PublicDepartment(code="thoracic_surgery", name="胸外科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597923381.html", category="其他科室", initial_visit_bookable=True, doctors=(PublicDoctor("6964433401", "黄晋熙", "副主任医师", "https://www.haodf.com/doctor/6964433401.html", None),)),
    PublicDepartment(code="cardiology", name="心血管内科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597923231.html", category="其他科室", initial_visit_bookable=True, doctors=(PublicDoctor("6964496900", "陈志强", "医师", "https://www.haodf.com/doctor/6964496900.html", None),)),
    PublicDepartment(code="pharmacy", name="药剂科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597920957.html", category="其他科室", initial_visit_bookable=False, doctors=(PublicDoctor("9032628583", "黄丹丹", "主管药师", "https://www.haodf.com/doctor/9032628583.html", None),)),
)
