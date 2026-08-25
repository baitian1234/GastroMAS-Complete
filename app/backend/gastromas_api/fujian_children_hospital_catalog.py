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
            PublicDoctor("541753077", "林宇", "副主任医师", "https://www.haodf.com/doctor/541753077.html", "腹股沟斜疝、隐睾、包茎、血管瘤、体表肿物及各种小儿先天性胃肠道畸形等，专业特长为小儿胃肠外科，新生儿外科，胎儿外科，小儿肿瘤及小儿便秘等疾病"),
            PublicDoctor("4117940271", "刘明坤", "副主任医师", "https://www.haodf.com/doctor/4117940271.html", "小儿普通外科疾病：如小儿疝气，鞘膜积液，包皮过长，包茎，隐睾，阑尾炎，肠套叠，脐疝，便秘，腹痛，腹胀，肠梗阻，阴唇粘连，舌系带短等。擅长肝胆疾病（先天性胆总管囊肿，胆道闭锁，胆石症），肝肠疾病（先天性巨结肠，肛直肠畸形，肛门闭锁）等新生儿外科疾病：新生儿食道闭锁，幽门肥厚，胃食管反流，肠闭锁，膈疝，脐膨出，腹裂，NEC等。擅长小儿微创治疗，擅长外科围手术期营养支持。"),
            PublicDoctor("541753386", "张炳", "副主任医师", "https://www.haodf.com/doctor/541753386.html", "产前咨询，小儿外科常见疾病：包茎，腹股沟斜疝、鞘膜积液、隐睾、便秘、先天性巨结肠、胃食管反流、胆道闭锁、胆总管囊肿等普外科常见疾病，尤其擅长小儿肿瘤诊治，如血管瘤，脉管畸形，肝母细胞瘤，肾母细胞瘤，神经母细胞瘤，横纹肌肉瘤，畸胎瘤，卵巢肿瘤，睾丸肿瘤等"),
            PublicDoctor("2088120689", "黄文华", "主治医师", "https://www.haodf.com/doctor/2088120689.html", "小儿疝气，鞘膜积液，包皮过长，包茎，隐睾，阑尾炎，肠套叠，各种先天畸形，先天性巨结肠，小儿肿瘤，便秘，腹痛，淋巴管瘤，腹胀，肠梗阻，肠闭锁，淋巴结肿大，血管瘤，舌系带过短，小阴唇粘连，肾积水，各类皮疹等。"),
            PublicDoctor("6964429853", "严磊", "主治医师", "https://www.haodf.com/doctor/6964429853.html", "小儿疝气，鞘膜积液，隐睾，包皮的诊治"),
            PublicDoctor("6964463452", "王允金", "主治医师", "https://www.haodf.com/doctor/6964463452.html", "小儿泌尿外科疾病诊断和治疗，对小儿泌尿外科常见病及多发病有一定的经验。"),
            PublicDoctor("6964517474", "张虹", "主治医师", "https://www.haodf.com/doctor/6964517474.html", "小儿普外科，小儿肿瘤外科"),
            PublicDoctor("6964648080", "陈运培", "主治医师", "https://www.haodf.com/doctor/6964648080.html", "擅长包茎，鞘膜积液，疝气，肾积水，血管瘤，淋巴管瘤，静脉畸形等小儿泌尿，血管外科常见病，多发病的诊治。"),
            PublicDoctor("6964392618", "陈建财", "主治医师", "https://www.haodf.com/doctor/6964392618.html", "擅长各种类型血管瘤、淋巴管瘤、动静脉畸形、动静脉瘘、K-T综合征、K-M综合征、血管肉瘤以及各类胎记、皮肤肿物的综合、全方位、优选方案诊治，治疗方法含血管瘤凝胶外用，各类口服药物治疗、激光治疗、各类硬化剂注射、血管介入栓塞及手术微创切除等综合治疗。"),
            PublicDoctor("9032070863", "白建喜", "主治医师", "https://www.haodf.com/doctor/9032070863.html", "小儿血管瘤和脉管畸形、实体肿瘤的诊治，包括神经母细胞瘤，肝母细胞瘤，肾母细胞瘤，各种肉瘤等。小儿普外科、新生儿外科常见疾病的诊治。小儿普通外科：包括小儿泌尿系常见问题、疝气、鞘膜积液、隐睾、包茎、脐疝、阑尾炎、肠套叠、便秘、腹痛、腹胀、黄疸、血便等，肝胆疾病(胆道闭锁、胆总管囊肿)、肛肠疾病（肛门闭锁、先天性巨结肠等）。新生儿外科：包括新生儿消化道畸形、造瘘术后、膈疝，腹壁畸形，新生儿坏死性小肠结肠炎等。"),
            PublicDoctor("9032110333", "郑超", "主治医师", "https://www.haodf.com/doctor/9032110333.html", "擅长包茎、小儿隐睾、腹股沟斜疝、鞘膜积液、体表肿物、婴幼儿便秘、小儿急腹症、各种儿童先天性畸形等疾病的诊治"),
            PublicDoctor("9032198578", "林晟", "主治医师", "https://www.haodf.com/doctor/9032198578.html", "动静脉畸形、静脉畸形、淋巴管畸形等各类血管畸形；肾动脉狭窄、视网膜母细胞瘤介入治疗；腹股沟斜疝、鞘膜积液、包茎、包皮过长、隐睾等小儿外科常见疾病诊疗。"),
            PublicDoctor("9032714171", "何渊彬", "主治医师", "https://www.haodf.com/doctor/9032714171.html", None),
            PublicDoctor("6964434575", "洪俊杰", "医师", "https://www.haodf.com/doctor/6964434575.html", "擅长小儿胸外科疾病，包括:鸡胸，漏斗胸，叉状肋，胸壁瘘管，肺囊腺瘤，隔离肺，气胸，乳糜胸，膈疝，先天性食道闭锁，纵隔肿瘤等疾病诊治。我们团队成功开展微创鸡胸／漏斗胸畸形矫正，微创胸腔镜肺叶/肺段切除术，微创胸腔镜膈疝修补术/膈肌折叠术，微创胸腔镜食道闭锁成形术，纵隔肿瘤切除术等手术方式。"),
            PublicDoctor("6964442663", "陈飞", "医师", "https://www.haodf.com/doctor/6964442663.html", "小儿疝气、包茎、鞘膜积液、良恶性肿瘤、先天性巨结肠、阑尾炎、血管瘤、新生儿肺炎、黄疸等疾病的诊治"),
            PublicDoctor("6964461950", "曾林熠", "医师", "https://www.haodf.com/doctor/6964461950.html", "血管瘤、淋巴管瘤、包皮、包茎、腹股沟斜疝、鞘膜积液、隐匿性阴茎、隐睾、尿道下裂、肾积水，肾脏肿瘤等疾病的诊治。"),
            PublicDoctor("6964480371", "陈志强", "医师", "https://www.haodf.com/doctor/6964480371.html", "肾积水，小儿疝气，包茎，鞘膜积液，尿频，遗尿症，小儿普外科等"),
            PublicDoctor("9031995808", "范建森", "医师", "https://www.haodf.com/doctor/9031995808.html", None),
            PublicDoctor("9032192644", "谢斯琦", "医师", "https://www.haodf.com/doctor/9032192644.html", None),
            PublicDoctor("9032193076", "陈伟明", "医师", "https://www.haodf.com/doctor/9032193076.html", None),
            PublicDoctor("9032242667", "郑伟军", "医师", "https://www.haodf.com/doctor/9032242667.html", None),
        ),
    ),
    PublicDepartment(
        code="pediatrics", name="儿科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972080869.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("75209", "陈同辛", "主任医师 教授", "https://www.haodf.com/doctor/75209.html", "免疫缺陷病诊治，如反复感染、免疫低下、先天性免疫缺陷"),
            PublicDoctor("6964473336", "陈玉云", "副主任医师", "https://www.haodf.com/doctor/6964473336.html", "儿童营养（包括满月后的早产儿、小于胎龄儿等）、短肠患儿营养（包括肠切除肠造瘘术后）、遗传代谢性疾病营养、血便、黄疸、过敏、湿疹、便秘、及腹泻等消化道疾病、支气管炎肺炎等呼吸道常见疾病。"),
            PublicDoctor("9032040115", "吴海霖", "副主任医师", "https://www.haodf.com/doctor/9032040115.html", "炎症性肠病、儿童便秘、喂养困难、幽门螺杆菌感染、消化性溃疡、胃食管反流、牛奶蛋白过敏、功能性胃肠病等疾病诊治；"),
            PublicDoctor("4553653679", "杨勇辉", "主治医师", "https://www.haodf.com/doctor/4553653679.html", "儿科常见病，小儿肾脏疾病、新生儿等疾病的诊治"),
            PublicDoctor("6964530614", "庄士豪", "主治医师", "https://www.haodf.com/doctor/6964530614.html", "湿疹与皮炎在内的小儿常见皮肤病、小儿呼吸及消化疾病诊治、发热及咳嗽指南解读、儿童疫苗评估、手足口病、疱疹性咽峡炎、猩红热、流感等传染病治疗以及科学指导儿童喂养问题"),
            PublicDoctor("6964541750", "林翊君", "主治医师", "https://www.haodf.com/doctor/6964541750.html", "呼吸、消化及遗传代谢性肝病。乳糖不耐受，牛奶蛋白过敏，腹泻，小儿黄疸，肝功能异常，胆汁淤积症，胆道闭锁、PFIC 、巨细胞病毒性肝炎、胆汁酸合成障碍、Alagille综合征、希特林蛋白缺乏症、酪氨酸血症、肝豆状核变性、糖原贮积病、尿素循环障碍。"),
            PublicDoctor("9032047526", "黄丽芳", "主治医师", "https://www.haodf.com/doctor/9032047526.html", "擅长于儿科消化道疾病，呼吸道感染等常见病的诊治。婴幼儿及儿童营养性疾病:喂养困难、营养不良、过敏营养、肥胖症等"),
            PublicDoctor("9032053702", "魏建行", "主治医师", "https://www.haodf.com/doctor/9032053702.html", "儿童呼吸系统常见病，儿童支气管镜检查，肺功能检查等。"),
            PublicDoctor("9032192709", "肖志斌", "主治医师", "https://www.haodf.com/doctor/9032192709.html", "对儿科常见病诊疗及危重症疾病的识别有一定的经验。"),
            PublicDoctor("9032670861", "黄思晗", "主治医师", "https://www.haodf.com/doctor/9032670861.html", None),
            PublicDoctor("9032861987", "陈久鹏", "主治医师", "https://www.haodf.com/doctor/9032861987.html", None),
        ),
    ),
    PublicDepartment(
        code="developmental_behavioral_pediatrics", name="发育行为儿科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972109984.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("3390446353", "金志娟", "副主任医师", "https://www.haodf.com/doctor/3390446353.html", "儿童喂养困难、营养不良、睡眠问题、生长迟缓、身材矮小、学习困难、注意缺陷多动障碍、孤独症谱系障碍、语言发育迟缓、抽动症等"),
            PublicDoctor("9032031299", "黄婷", "医师", "https://www.haodf.com/doctor/9032031299.html", "擅长儿童生长发育、多动症、抽动症、语言发育评估，儿童营养、喂养相关问题，常规体检、入园体检等。"),
            PublicDoctor("9032061352", "王依萍", "医师", "https://www.haodf.com/doctor/9032061352.html", None),
            PublicDoctor("9032080429", "毛鸿杰", "医师", "https://www.haodf.com/doctor/9032080429.html", None),
            PublicDoctor("9032081474", "陈熔", "医师", "https://www.haodf.com/doctor/9032081474.html", "儿童生长发育评估、儿童营养及喂养相关问题、儿童食物过敏、儿童睡眠问题、儿童心理行为发育评估（发育迟缓、语言问题、多动症、抽动症等）、儿童家庭养育咨询等。"),
            PublicDoctor("9032383924", "陈鑫", "医师", "https://www.haodf.com/doctor/9032383924.html", None),
        ),
    ),
    PublicDepartment(
        code="heart_center", name="心脏中心", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972090100.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("5178692767", "罗凯", "主治医师 讲师", "https://www.haodf.com/doctor/5178692767.html", "新生儿及学龄前儿童先天性心脏病筛查与诊断；18岁以下儿童常见及危重先天性心脏病及大血管畸形外科治疗；单纯先心病（室间隔缺损，房间隔缺损，动脉导管未闭，部分型肺静脉异位引流，三房心，血管环等）右侧腋下美容切口手术，左侧背部及胸骨正中小切口微创手术"),
            PublicDoctor("132218", "王顺民", "主任医师 教授", "https://www.haodf.com/doctor/132218.html", "擅长各类复杂先天性心脏病外科根治和简单先心病微创治疗。外科技术包括肺动脉吊带和气管狭窄滑片技术，还包括大动脉错位，完全性肺静脉异位引流，右室双出口，单心室，永存动脉干，法乐四联症，肺动脉闭锁，主动脉弓缩窄或中断，完全性房室通道等等"),
            PublicDoctor("5563826206", "吉炜", "副主任医师 讲师", "https://www.haodf.com/doctor/5563826206.html", "快速型心律失常儿童心律失常的射频消融术，如阵发性室上性心动过速、室性早搏、房性早搏、房性心动过速、心房扑动、室性心动过速；尤其擅长难治性、复发性、伴随心脏结构畸形、伴随心功能不全的心律失常手术治疗。临近希氏束及重要传导系统附近病灶的射频消融及冷冻消融，如希氏束旁路，希氏束旁室性早搏，分支型室性早搏的射频消融及冷冻消融。缓慢型心律失常儿童心脏病器械植入，如房室传导阻滞、窦房结功能障碍的永久起搏器植入及无导线起搏器植入，室性心律失常（儿茶酚胺敏感性多形性室速、长QT间期综合征、Brugada综合征）的埋藏式心律转复除颤仪（ICD）植入，完全性左束支传导阻滞，心力衰竭的左束支起搏及心脏再同步化治疗。"),
            PublicDoctor("5688848729", "戴望胜", "主治医师", "https://www.haodf.com/doctor/5688848729.html", None),
            PublicDoctor("9032199125", "孙锴鹏", "医师", "https://www.haodf.com/doctor/9032199125.html", None),
        ),
    ),
    PublicDepartment(
        code="pediatric_urology", name="小儿泌尿科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972040663.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("541756849", "崔旭", "副主任医师 讲师", "https://www.haodf.com/doctor/541756849.html", "擅长儿童排尿功能障碍性疾病的诊治，如儿童尿频、尿急、遗尿、膀胱过度活动症、神经源性膀胱等疾病的诊治，尤其擅长尿动力学，无创排尿功能治疗，骶神经刺激器植入等技术。擅长小儿泌尿外科常见及疑难疾病的诊治，儿童结石病诊治，例如儿童包皮扩张及环套治疗，儿童肾结石、肾积水、膀胱输尿管返流病、包茎、隐睾、鞘膜积液、隐匿性阴茎等。擅长儿童泌尿外科微创腔道内技术如经皮肾镜、输尿管软/硬镜下激光技术，各项微创腹腔镜及机器人手术技术。"),
            PublicDoctor("541753969", "陈流", "副主任医师 副教授", "https://www.haodf.com/doctor/541753969.html", "硕士研究生导师，对小儿泌尿系统各种疾病治疗有深入研究，擅长1. 鞘膜积液、隐睾、腹股沟斜疝的微创治疗。2. 小儿阴茎疾患的诊疗，如尿道下裂、小阴茎、包茎、隐匿性阴茎等。3. 先天性肾积水的微创治疗。4. 尿路感染的诊治。5. 尿路结石、两性畸形的综合治疗。"),
            PublicDoctor("9031932039", "陈书申", "主治医师", "https://www.haodf.com/doctor/9031932039.html", "擅长小儿泌尿外科疾病诊治：精索静脉曲张，隐匿性阴茎、包茎、尿道下裂、隐睾、泌尿道感染、腹股沟斜疝、鞘膜积液等擅长男科常见疾病诊断及治疗"),
            PublicDoctor("6964471419", "许隆耀", "医师", "https://www.haodf.com/doctor/6964471419.html", "1泌尿外科常见病及多发病诊疗常规，夜尿.遗尿等功能性泌尿疾患。熟练掌握膀胱输尿管返流.肾积水.肾结石等常见疾病诊治。2包茎，疝气，隐睾等小儿外科常见病多发病。"),
            PublicDoctor("9032386111", "周馨玉", "护师", "https://www.haodf.com/doctor/9032386111.html", None),
        ),
    ),
    PublicDepartment(
        code="neurosurgery", name="神经外科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972099970.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("287752", "宋云海", "副主任医师", "https://www.haodf.com/doctor/287752.html", "重度颅脑外伤、脑积水、蛛网膜囊肿，各种脊柱裂、狭颅症、脑脊髓肿瘤，功能性神经外科治疗包括癫痫及脑瘫外科等"),
            PublicDoctor("544437709", "荆俊杰", "副主任医师 副教授", "https://www.haodf.com/doctor/544437709.html", "小儿脑肿瘤、小儿脑积水,新生儿脑出血、脑脊膜膨出，脊髓栓系综合征、儿童颅脑损伤、儿童脑动静脉畸形、儿童颅内海绵状血管瘤。"),
            PublicDoctor("544446728", "赵清爽", "副主任医师", "https://www.haodf.com/doctor/544446728.html", "神经外科常见疾病，专注于小儿神经外科，擅长儿童脑肿瘤的综合治疗、狭颅症及颅骨畸形的矫形治疗、脑性瘫痪的外科治疗、脊髓栓系、儿童脑出血、脑积水等各类儿童神经系统疾病的诊断和治疗。"),
            PublicDoctor("9032023868", "应建彬", "主治医师", "https://www.haodf.com/doctor/9032023868.html", "儿童神经系统疾病。特别是儿童神经系统肿瘤的综合治疗，颅脑外伤的诊治以及儿童脑出血的治疗。"),
            PublicDoctor("9032028649", "张桃桃", "医师", "https://www.haodf.com/doctor/9032028649.html", None),
        ),
    ),
    PublicDepartment(
        code="dermatology", name="皮肤科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972039960.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("886965048", "邓丹", "副主任医师 副教授", "https://www.haodf.com/doctor/886965048.html", "主攻儿童皮肤外科、成人美容外科治疗。 团队业务包含： 1.小儿皮肤外伤和疤痕修复，胎记（皮脂腺痣、疣状痣、痣与巨痣、毛母质瘤、太田痣、咖啡斑、血管瘤、鲜红斑痣等）； 2.皮肤良恶性肿瘤治疗（痣、脂溢性角化、日光性角化病、基底细胞癌、皮肤鳞癌、黑色素瘤、乳房外Paget‘s病、隆突性皮肤纤维肉瘤）和创面修复，烧烫伤疤痕、瘢痕疙瘩、手术后疤痕（甲状腺/剖腹产术后疤痕）、瘢痕癌的治疗； 3.特需服务：皮肤注射美容（肉毒素除皱、玻尿酸充填、腋臭）、光电美容（祛斑、光子嫩肤、点阵激光）、皮肤微整形（埋线提升、脂肪充填）、瘢痕修复等； 4.临床研究性治疗：先天性巨痣、泛发性疣状痣、汗孔角化症、遗传性大疱表皮松解症的外科治疗。"),
            PublicDoctor("406778592", "刘晓依", "副主任医师", "https://www.haodf.com/doctor/406778592.html", "诊疗专长: 1. 婴儿血管瘤的综合治疗，2. 鲜红斑痣治疗（激光治疗，光动力治疗）3. 咖啡斑，太田痣等色素性血管性疾病的激光治疗4. 儿童过敏性皮肤病如湿疹、特应性皮炎、荨麻疹等常见儿童皮肤病的诊治"),
            PublicDoctor("6964374238", "杨蓓蓓", "主治医师", "https://www.haodf.com/doctor/6964374238.html", "儿童炎症性、过敏性皮肤病，儿童损容性皮肤病的诊治。"),
            PublicDoctor("9031921915", "关羽", "主治医师", "https://www.haodf.com/doctor/9031921915.html", None),
        ),
    ),
    PublicDepartment(
        code="nephrology_rheumatology_immunology", name="肾脏/风湿免疫科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972015883.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("87264", "余自华", "主任医师 教授", "https://www.haodf.com/doctor/87264.html", "主要从事儿童肾脏病的诊断和治疗，擅长肾病综合征、血尿、狼疮性肾炎/系统性红斑狼疮、蛋白尿、Alport综合征、罕见遗传性肾脏疾病、紫癜性肾炎/过敏性紫癜、IgA肾病、溶血尿毒综合征、急性肾炎、乙型肝炎病毒相关性肾炎、泌尿道感染、肾小管酸中毒、肾小管间质性疾病、多囊肾、急性肾损伤、急性肾衰竭和慢性肾脏病等儿童疑难危重肾脏病的精准诊断、规范化和个体化治疗。"),
            PublicDoctor("4551570015", "赵锋", "副主任医师", "https://www.haodf.com/doctor/4551570015.html", "儿童肾脏病、呼吸系统疾病、先天性遗传代谢性疾病的诊断和治疗"),
            PublicDoctor("5379542491", "童华娟", "医师", "https://www.haodf.com/doctor/5379542491.html", "儿童肾病综合征、紫癜性肾炎、急性肾炎、IgA肾病、血尿蛋白尿、囊肿性肾脏病及血液性疾病的诊疗"),
        ),
    ),
    PublicDepartment(
        code="orthopedics", name="骨科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972050153.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("6964461210", "陈辉", "副主任医师", "https://www.haodf.com/doctor/6964461210.html", "髋关节发育不良脱位，多指趾，脑瘫，儿童骨折"),
            PublicDoctor("9032190649", "郑子兵", "主治医师", "https://www.haodf.com/doctor/9032190649.html", "尤其擅长小儿手多指，并指，足多趾，并趾，四肢骨折，手外伤，先天性髋关节发育不良早期筛查治疗，先天性马蹄内翻足诊治，膝关节运动损伤，骨关节感染等骨科常见病的诊疗"),
            PublicDoctor("541754257", "林恺楠", "主治医师", "https://www.haodf.com/doctor/541754257.html", "擅长手外科先天畸形如多指（趾），并指（趾），狭窄性腱鞘炎，腱鞘囊肿等疾病的诊治，并对小儿骨科常见疾病，如四肢骨折的微创治疗，小儿斜颈斜头的诊查评估，髋关节发育不良，马蹄内翻足，O（X）型腿，小儿步态异常，骨、关节感染等疾病有丰富经验。"),
        ),
    ),
    PublicDepartment(
        code="rehabilitation", name="康复科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597802111.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("9032110355", "廖丽君", "主治医师", "https://www.haodf.com/doctor/9032110355.html", "擅长儿童生长发育迟缓、孤独症（自闭症）、注意力缺陷多动障碍、抽动症、语言发育迟缓等疾病的诊治；擅长儿童青少年脊柱侧弯、体态异常的诊治；擅长婴幼儿斜颈的诊治。"),
            PublicDoctor("9032382551", "丁怀利", "主治医师", "https://www.haodf.com/doctor/9032382551.html", None),
            PublicDoctor("9032804003", "卢皓瀚", "主管技师", "https://www.haodf.com/doctor/9032804003.html", "儿童脑瘫、发育迟缓、早产儿新生儿早期干预、斜颈康复、脊柱侧弯康复，呼吸康复、骨科术后康复、肌骨疼痛康复，产后康复等。"),
        ),
    ),
    PublicDepartment(
        code="neonatal_surgery", name="新生儿外科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597921922.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("4117940271", "刘明坤", "副主任医师", "https://www.haodf.com/doctor/4117940271.html", "小儿普通外科疾病：如小儿疝气，鞘膜积液，包皮过长，包茎，隐睾，阑尾炎，肠套叠，脐疝，便秘，腹痛，腹胀，肠梗阻，阴唇粘连，舌系带短等。擅长肝胆疾病（先天性胆总管囊肿，胆道闭锁，胆石症），肝肠疾病（先天性巨结肠，肛直肠畸形，肛门闭锁）等新生儿外科疾病：新生儿食道闭锁，幽门肥厚，胃食管反流，肠闭锁，膈疝，脐膨出，腹裂，NEC等。擅长小儿微创治疗，擅长外科围手术期营养支持。"),
            PublicDoctor("843157610", "林云峰", "副主任医师", "https://www.haodf.com/doctor/843157610.html", "过敏性疾病（反复湿疹、荨麻疹、腹泻、便血、鼻涕、喷嚏、鼻塞、呼噜、咳嗽、喘息）诊治，小儿发烧，咳嗽，腹泻等常见病诊治，早产儿养护，儿童早教，保健。"),
            PublicDoctor("6964484966", "欧阳夏", "医师", "https://www.haodf.com/doctor/6964484966.html", None),
        ),
    ),
    PublicDepartment(
        code="plastic_burn_surgery", name="整形烧伤科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972099833.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("3836898181", "王学明", "副主任医师", "https://www.haodf.com/doctor/3836898181.html", "1.大面积烧伤救治2.疑难创面修复3.创伤后畸形与瘢痕的修复4.皮肤软组织扩张术5.爪形手整复术6.增生性瘢痕和瘢痕疙瘩的治疗7.面部年轻化手术及微整形8.形体雕塑及妇科整形"),
            PublicDoctor("4769049638", "何德荣", "主治医师", "https://www.haodf.com/doctor/4769049638.html", "漏斗胸、鸡胸、叉状肋等的胸腔镜微创治疗。胸腔镜微创治疗纵隔肿瘤、隔离肺等。对胸壁畸形的治疗有较丰富的经验。"),
        ),
    ),
    PublicDepartment(
        code="neurology", name="神经内科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597812527.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("174995", "周有峰", "主任医师 副教授", "https://www.haodf.com/doctor/174995.html", "擅长儿童神经系统疾病，如癫痫，热性惊厥，抽动障碍，注意缺陷多动障碍，发育迟缓，智力障碍，中枢神经脱髓鞘病变，外周脱髓鞘病变，肌无力，头痛，睡眠障碍等儿童神经系统疾病诊治。"),
            PublicDoctor("6964455134", "胡春辉", "副主任医师", "https://www.haodf.com/doctor/6964455134.html", "小儿神经内科疾病，小儿癫痫、抽动症、脑发育不良、发育迟缓、注意力缺陷与多动障碍、运动障碍、自身免疫性脑炎、中枢神经系统脱髓鞘病等疾病的诊治，尤其是难治性癫痫、癫痫性脑病、发育性脑病、早发性癫痫脑病、发育性癫痫性脑病的诊治。  对遗传性癫痫，离子通道基因突变相关癫痫(钠离子通道、钾离子通道、钙离子通道)深有研究，尤其是SCN8A、CACNA1E、KCNQ2、CDKL5、SMC1A等基因突变相关癫痫的诊治。"),
        ),
    ),
    PublicDepartment(
        code="pediatric_pulmonology", name="小儿呼吸科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972022250.html", category="儿科", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("14983", "张皓", "主任医师", "https://www.haodf.com/doctor/14983.html", "对各种反复咳嗽、喘息，肺炎，尤其伴发肺功能下降，肺功能持续不愈的呼吸道疾病治疗，在全国享有非常高的声誉"),
            PublicDoctor("6964410382", "张智楠", "主治医师", "https://www.haodf.com/doctor/6964410382.html", "儿科常见疾病的诊治，以及小儿急危重症的诊治，气管镜取异物，探查。"),
        ),
    ),
    PublicDepartment(code="hematology_oncology", name="血液肿瘤科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597802645.html", category="儿科", initial_visit_bookable=True, doctors=(PublicDoctor("9032670863", "尹伟民", "主诊医师", "https://www.haodf.com/doctor/9032670863.html", None),)),
    PublicDepartment(code="endocrinology_genetics_metabolism", name="内分泌遗传代谢科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597803371.html", category="儿科", initial_visit_bookable=True, doctors=(PublicDoctor("6964434570", "周清", "主治医师", "https://www.haodf.com/doctor/6964434570.html", "擅长：擅长儿童内分泌遗传代谢病的诊治，如儿童糖尿病、性早熟、矮小症、甲状腺疾病、生长发育评估等以及儿童常见病、多发病的诊治。"),)),
    PublicDepartment(code="allergy_immunology", name="过敏免疫科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597924080.html", category="特色诊疗", initial_visit_bookable=True, doctors=(PublicDoctor("9032801506", "李静晶", "主治医师", "https://www.haodf.com/doctor/9032801506.html", "擅长儿童常见的过敏性疾病，如支气管哮喘、慢性咳嗽、反复喘息、过敏性鼻炎、食物过敏、湿疹、特应性皮炎、荨麻疹等，同时对螨脱敏治疗有丰富临床经验"),)),
    PublicDepartment(code="nursing", name="护理部", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597923857.html", category="特色诊疗", initial_visit_bookable=False, doctors=(PublicDoctor("9032772952", "黄雨珊", "护师", "https://www.haodf.com/doctor/9032772952.html", None),)),
    PublicDepartment(
        code="otolaryngology", name="耳鼻咽喉科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597808272.html", category="其他科室", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("3264863964", "辛渊", "副主任医师", "https://www.haodf.com/doctor/3264863964.html", "对儿童鼻炎、鼾症、腺样体肥大、阻塞性睡眠呼吸暂停综合征、口呼吸等上气道疾病；中耳炎、听力障碍、耳畸形等耳部疾病；喉软化、喉狭窄、喉肿瘤、喉裂等喉部畸形有丰富的治疗经验。迄今主持并参与了5项国家级课题，发表多篇SCI论文及国内论著。"),
            PublicDoctor("11989", "焦宇", "主任医师", "https://www.haodf.com/doctor/11989.html", "腺样体肥大、扁桃体肥大、分泌性中耳炎、鼻炎、口呼吸、鼾病；耳前瘘管、副耳、鳃裂瘘管；听力障碍、助听器与人工耳蜗植入；中耳炎；鼻窦炎、鼻息肉；甲状舌管囊肿；耳鼻咽喉头颈部肿瘤；喉喘鸣、喉囊肿、喉软化。"),
            PublicDoctor("3228899097", "马淑巍", "主治医师", "https://www.haodf.com/doctor/3228899097.html", "鼻炎，鼻窦炎，中耳炎，扁桃体腺样体低温等离子射频手术治疗。"),
            PublicDoctor("9032380482", "张秋韵", "主治医师", "https://www.haodf.com/doctor/9032380482.html", None),
            PublicDoctor("9032288386", "游永晶", "医师", "https://www.haodf.com/doctor/9032288386.html", None),
            PublicDoctor("9032381875", "刘馨颖", "康复师", "https://www.haodf.com/doctor/9032381875.html", None),
            PublicDoctor("9032625793", "徐青青", "医师", "https://www.haodf.com/doctor/9032625793.html", None),
        ),
    ),
    PublicDepartment(
        code="ultrasound", name="超声科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597922234.html", category="其他科室", initial_visit_bookable=False,
        doctors=(
            PublicDoctor("4605606625", "张雪华", "主任医师", "https://www.haodf.com/doctor/4605606625.html", "髋关节疾病"),
            PublicDoctor("9032711703", "黄赛凤", "医师", "https://www.haodf.com/doctor/9032711703.html", None),
            PublicDoctor("9032711778", "滕阅", "医师", "https://www.haodf.com/doctor/9032711778.html", None),
            PublicDoctor("9032711840", "施惠青", "医师", "https://www.haodf.com/doctor/9032711840.html", None),
        ),
    ),
    PublicDepartment(
        code="pediatric_ophthalmology", name="小儿眼科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972062110.html", category="其他科室", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("9032016066", "方成", "主治医师", "https://www.haodf.com/doctor/9032016066.html", "近视 远视  散光 斜视 弱视  早产儿视网膜病变"),
            PublicDoctor("9032029810", "沈惠玲", "主治医师", "https://www.haodf.com/doctor/9032029810.html", "近视、远视、散光、斜视、弱视、泪道阻塞、眼睑结膜肿物、角结膜炎、干眼、视疲劳、早产儿视网膜病变等。"),
            PublicDoctor("9031977118", "张婉瑜", "医师", "https://www.haodf.com/doctor/9031977118.html", "擅长近视、远视、散光、倒睫、眼睑肿物、小儿斜弱视、早产儿视网膜病变、泪道阻塞等诊治。对过敏性结膜炎、眼眶肿物切除等也有一定经验。"),
            PublicDoctor("9032101853", "黄恩纳", "医师", "https://www.haodf.com/doctor/9032101853.html", "常见小儿眼表及泪道疾病；近视防控；眼睑肿物、睑内翻和倒睫、小儿泪道堵塞的手术治疗"),
        ),
    ),
    PublicDepartment(
        code="stomatology", name="口腔科", source_url="https://www.haodf.com/hospital/6972159809/keshi/6972080898.html", category="其他科室", initial_visit_bookable=True,
        doctors=(
            PublicDoctor("9032001488", "王松", "主治医师", "https://www.haodf.com/doctor/9032001488.html", "儿童、青少年口腔舒适化全麻治疗、特殊儿童（自闭症、发育迟缓儿童）口腔治疗、儿童青少年及成人牙齿疼痛、牙龈肿痛、牙外伤序列治疗、唇系带美容修整、各类儿童及成人牙周疾病的诊治、复杂埋伏阻生牙拔除以及牙体美容修复和缺失牙的序列治疗。"),
            PublicDoctor("9032190218", "徐柳芳", "医师", "https://www.haodf.com/doctor/9032190218.html", "擅长舌系带过短、龋病、牙髓病、根尖周病、地包天矫治、复杂牙拔除、牙外伤、口腔颌面部裂伤及口腔肿物等诊疗。"),
            PublicDoctor("9031957151", "孙丽君", "主任医师", "https://www.haodf.com/doctor/9031957151.html", "口呼吸、地包天、腺样体面容的早期干预；儿童及青少年牙齿不齐的正畸治疗；各类疑难错颌畸形的正畸治疗。"),
        ),
    ),
    PublicDepartment(code="laboratory_medicine", name="检验科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597921574.html", category="其他科室", initial_visit_bookable=False, doctors=(PublicDoctor("9032674742", "詹志嵩", "检验技师", "https://www.haodf.com/doctor/9032674742.html", None), PublicDoctor("9032718061", "骆飞", "医师", "https://www.haodf.com/doctor/9032718061.html", None))),
    PublicDepartment(code="traditional_chinese_medicine", name="中医科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597802168.html", category="其他科室", initial_visit_bookable=True, doctors=(PublicDoctor("9032110657", "胡剑云", "医师", "https://www.haodf.com/doctor/9032110657.html", "擅长：运用中药、针灸、推拿等中医传统疗法治疗过敏性鼻炎、消化不良、慢性腹泻、便秘、厌食、积滞、抽动症、慢性咳嗽、小儿体质调理等。"), PublicDoctor("9032860864", "黄涛", "医师", "https://www.haodf.com/doctor/9032860864.html", "中西医结合治疗儿科疾病：1、呼吸系统（鼻炎、腺样体肥大、哮喘、反复呼吸道感染、肺炎）；2、消化系统（厌食、便秘、腹泻、腹痛、肥胖）；3、神经系统（注意力缺陷、多动症、抽动障碍、夜间哭闹、多汗症）；4、内分泌系统（性早熟、矮小症）；5、泌尿系统（遗尿、过敏性紫癜、肾病综合征、蛋白尿）"))),
    PublicDepartment(code="radiology", name="放射科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597921069.html", category="其他科室", initial_visit_bookable=False, doctors=(PublicDoctor("873275841", "方如旗", "副主任医师 副教授", "https://www.haodf.com/doctor/873275841.html", "妇儿影像诊断"),)),
    PublicDepartment(code="radiotherapy", name="放疗科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597804715.html", category="其他科室", initial_visit_bookable=False, doctors=(PublicDoctor("9032169990", "林曦瑾", "医师", "https://www.haodf.com/doctor/9032169990.html", None),)),
    PublicDepartment(code="thoracic_surgery", name="胸外科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597923381.html", category="其他科室", initial_visit_bookable=True, doctors=(PublicDoctor("6964433401", "黄晋熙", "副主任医师", "https://www.haodf.com/doctor/6964433401.html", "擅长胸腔镜微创治疗肺囊腺瘤、隔离肺，微创手术及保守治疗漏斗胸、鸡胸，以及微创治疗手汗症、纵隔肿瘤等小儿胸外科疾病；团队主要成果：国内较早开展小儿单孔胸腔镜手术、完成出生第2天低龄儿胸腔镜肺叶切除术、全胸腔镜下精准肺段切除术、开展“mimics精准肺亚段三维重建技术”。"),)),
    PublicDepartment(code="cardiology", name="心血管内科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597923231.html", category="其他科室", initial_visit_bookable=True, doctors=(PublicDoctor("6964496900", "陈志强", "医师", "https://www.haodf.com/doctor/6964496900.html", "高血压病，冠心病，心衰，心律失常等心脏病诊治。熟悉内科常见病的诊治。"),)),
    PublicDepartment(code="pharmacy", name="药剂科", source_url="https://www.haodf.com/hospital/6972159809/keshi/9597920957.html", category="其他科室", initial_visit_bookable=False, doctors=(PublicDoctor("9032628583", "黄丹丹", "主管药师", "https://www.haodf.com/doctor/9032628583.html", None),)),
)
