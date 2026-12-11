import argparse, json


def str2json(s): return json.loads(s)


def str2bool(v):
    if isinstance(v, bool): return v
    return str(v).lower() in ('yes', 'true', 't', 'y', '1')


parser = argparse.ArgumentParser()

# REST
parser.add_argument('--portsToExpose', dest='ports_to_expose', type=str, required=False)

# Outgoing HTTP: base URL of the autopilot service (ALIDA does not inject it)
parser.add_argument('--autopilot_url', dest='autopilot_url', type=str, required=True)

# Initial line configuration
parser.add_argument('--load_speed', dest='load_speed', type=float, required=False, default=5)
parser.add_argument('--pallet_speed', dest='pallet_speed', type=float, required=False, default=10)
parser.add_argument('--robot_speed', dest='robot_speed', type=float, required=False, default=4)
parser.add_argument('--max_queue_size', dest='max_queue_size', type=float, required=False, default=20)
parser.add_argument('--ready_packages', dest='ready_packages', type=float, required=False, default=500)
parser.add_argument('--ready_pallets', dest='ready_pallets', type=float, required=False, default=10)
parser.add_argument('--pallet_speed_cycle_seconds', dest='pallet_speed_cycle_seconds', type=float, required=False, default=300)

args, unknown = parser.parse_known_args()
