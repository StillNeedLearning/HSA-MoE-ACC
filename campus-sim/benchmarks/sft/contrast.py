"""Additional 50 contrast pairs. Inputs generated from declared scenarios;
no model completions, test examples or score-derived replacements."""
from samples import *
from build_train import train

def supplement():
    d=dict(prefix='S',rows=[],packets=[])
    def add(family,a,b):
        pid=f"K{1+len(d['rows'])//2:02}"
        for text,spec,params in [a,b]:
            record(d,family,text,spec,pair=pid,**params)
            d['rows'][-1]['id']=d['packets'][-1]['id']=f"K{len(d['rows']):03}"
    for text,action in [
        ('本次运送任务限无人机，检测包送A区，条件不符就停止。','DTKIT05:YA'),
        ('小车现在去C区接设备箱，装好就留在当地。','RPBOX10:C'),
        ('只调飞行器，没法直接出勤就不要出发。目的地是码头。','DNY'),
        ('请让小车立即查一遍通信塔，不能换设备。','RIX'),
        ('现在要无人机到B区做巡查，请别替我先加充电。','DIB'),
        ('地面车这次需要把医疗物资运去通信塔，直接办，条件不够就不办。','RTMED8:YX')]:
        batt=(68,94)
        low=(7,batt[1]) if action[0]=='D' else (batt[0],8)
        add('energy_gate',(text,action,dict(battery=batt)),(text,'',dict(battery=low,why='指定设备不可直接出勤')))
    for text,op in [
      ('巡检C区的一台设备从现在能走的当中选。','IC'),
      ('请调一个能立刻出动的去通信塔，不指定车还是飞机。','NX'),
      ('服务要求为巡视医疗站，当前不用补电的设备去即可。','IM'),
      ('我只要一台出发到B区，谁有电谁去。','NB'),
      ('哪个电量占比高就让哪个去检查A区。','IA'),
      ('取走检测包原地待命这单，让电量更高的去接。','PKIT05:Y')]:
        compare=op in ('IA','PKIT05:Y')
        aa,bb=((91,64),(53,64)) if compare else ((67,5),(11,83))
        add('allocation',(text,'D'+op,dict(battery=aa)),(text,'R'+op,dict(battery=bb)))
    for text,spec,wrong in [
      ('小车接单，到通信塔取备件箱后等通知。','RPBOX1:X','B'),
      ('检测包只请无人机到医疗站提取。','DPKIT05:M','C'),
      ('把A区的设备箱用车运到C区，限从A区发货。','RTBOX10:AC','Y'),
      ('小车负责从B区取医疗物资然后送到A区。','RTMED8:BA','M')]:
        item,sites=spec[2:].split(':')
        add('stock_gate',(text,spec,dict(moved={item:sites[0]})),(text,'',dict(moved={item:wrong},why='指明的起点无这件货')))
    for text,spec,cargo,agent in [
       ('无人机把已经随身携带的KIT05交到通信塔。','DUKIT05:X','KIT05','D'),
       ('已装上小车的医疗物资请卸在C区。','RUMED8:C','MED8','R')]:
        add('stock_gate',(text,spec,dict(hold=(cargo,agent))),(text,'',dict(why='设备未装所述物品')))
    for text,prefix,sites,dest in [
        ('让无人机带检测包飞去医疗站交货，先到有货的地方取。','DTKIT05','BX','M'),
        ('小车这趟去把设备箱送到A区，按库存取。','RTBOX10','MY','A'),
        ('备件箱在哪里就让小车去哪里，装上不送。','RPBOX1','MC',''),
        ('找出检测包的位置，交给无人机去装载后待命。','DPKIT05','CY',''),
        ('用小车送MED8到B区，起点随库存地点变化。','RTMED8','AC','B'),
        ('请用小车把检测包转到通信塔去。','RTKIT05','MA','X')]:
        add('stock_source',*((text,prefix+':'+site+dest,dict(moved={prefix[2:]:site})) for site in sites))
    for text,place,unknown,spec in [
        ('地面设备下一处要检查的是{}。','医疗站','物流站','RIM'),
        ('给无人机的下一站是{}。','A区','K区','DNA'),
        ('能给我看看小车开往{}的路线吗，暂时不用动。','B区','P区','RVB'),
        ('无人机只需要飞抵{}，不巡查。','通信塔','信号楼','DNX'),
        ('安排小车开往码头，再到{}停下。','A区','滨河路','RNYA'),
        ('让小车和无人机分开行动，小车开向{}，无人机巡检C区。','通信塔','东门','RNX DIC'),
        ('小车去取货，是编号{}，装车为止。','BOX10','BOX12','RPBOX10:C'),
        ('指定无人机配送到B区，发运的是{}。','KIT05','KIT09','DTKIT05:YB')]:
        add('entity_gate',(text.format(place),spec,{}),(text.format(unknown),'',dict(why='目录未列出目标或货号')))
    for text,op in [
        ('这单交给{}，目标地点是医疗站。','NM'),
        ('检查码头的任务由{}接手。','IY'),
        ('去给{}补一下电。','C'),
        ('先把{}到A区的规划画出来，不移动。','VA'),
        ('请{}把码头的检测包交到C区。','TKIT05:YC'),
        ('这趟{}先去巡检B区，结束后就补电。','IB')]:
        add('agent_swap',*((text.format(label),a+op+(' '+a+'C' if op=='IB' else ''),{}) for a,label in [('D','无人机'),('R','小车')]))
    for text,spec in [
        ('{}需要把BOX1运到医疗站。','RTBOX1:AM'),
        ('请{}领走设备箱后装好待命。','RPBOX10:C')]:
        add('capacity',(text.format('小车'),spec,{}),(text.format('无人机'),'',dict(why='超载')))
    for who,agent,site,code in [('无人机','D','A区','A'),('小车','R','C区','C'),('小车','R','码头','Y')]:
        add('preview',(f'{who}去{site}的线路只做规划，不实际出动。',agent+'V'+code,{}),
                      (f'{who}去{site}的线路直接执行，实际出动。',agent+'N'+code,{}))
    for who,agent,site,code in [('小车','R','B区','B'),('无人机','D','码头','Y'),('无人机','D','通信塔','X')]:
        add('verb',(f'要{who}在{site}完成安全巡查。',agent+'I'+code,{}),
                   (f'要{who}在{site}就位。',agent+'N'+code,{}))
    for task1,task2,fst,snd in [
        ('去C区','巡检A区','NC','IA'),('充电','到医疗站','C','NM'),
        ('巡查码头','到B区','IY','NB'),('到A区','巡检通信塔','NA','IX')]:
        add('split_duties',(f'空中的设备{task1}，地面的设备{task2}。','D'+fst+' R'+snd,{}),
                           (f'地面的设备{task1}，空中的设备{task2}。','R'+fst+' D'+snd,{}))
    assert len(d['rows'])==100 and sum(not x['expect'] for x in d['rows'])==22
    return d

if __name__=='__main__':
    d=supplement()
    save(d,'contrast')
    orig=train()
    for k in ('rows','packets'):orig[k].extend(d[k])
    save(orig,'diverse')
