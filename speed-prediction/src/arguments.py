import argparse, json


def str2json(s): return json.loads(s)


def str2bool(v):
    if isinstance(v, bool): return v
    return str(v).lower() in ('yes', 'true', 't', 'y', '1')


parser = argparse.ArgumentParser()

# REST
parser.add_argument('--portsToExpose', dest='ports_to_expose', type=str, required=False)

# Endpoint port (Designer HTTP circle): wire it to the autopilot input-dataset-2
parser.add_argument('--output-dataset', dest='output_dataset', type=str, required=False, default=None)

args, unknown = parser.parse_known_args()
