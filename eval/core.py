"""Focused hypothesis evaluation; blind common anchors, then one call per branch."""
import area2
KINDS={'core_anchors':'anchors','core_trajectory':'trajectory'}

def make_tasks(docs,repeats):
    tasks=area2.make_tasks(docs,repeats)
    for task in tasks:task['kind']='core_'+task['kind']
    return tasks

def input_packet(doc,task,anchor_result=None):
    return area2.input_packet(doc,{**task,'kind':KINDS[task['kind']]},anchor_result)

def automatic_result(packet,kind):
    return area2.automatic_result(packet,KINDS[kind])
