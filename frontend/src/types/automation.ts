export type AutomationMode = 'sorting' | 'arm_pick';
export type BottleColor = 'red' | 'blue' | 'yellow';

export interface GateTimingConfig {
  travel_delay_s: number;
  hold_duration_s: number;
  closed_angle: number;
  open_angle: number;
}

export interface ArmPickPoses {
  pick_approach: number[];
  pick_grasp: number[];
  safe_lift: number[];
  drop_red: number[];
  drop_blue: number[];
  drop_yellow: number[];
}

export interface AutomationConfig {
  mode: AutomationMode;
  run_on_pi?: boolean;
  auto_start_on_pi_boot?: boolean;
  belt_invert?: boolean;
  belt_speed_hz: number;
  roi: number[];
  min_area_pct: number;
  confirm_frames: number;
  pick_align_delay_s: number;
  arm_speed_dps: number;
  grasp_angle: number;
  release_angle: number;
  gates: Record<BottleColor, GateTimingConfig>;
  arm_poses: ArmPickPoses;
  hsv_ranges?: Record<BottleColor, number[][][]>;
}

export interface AutomationState {
  running: boolean;
  mode: AutomationMode;
  phase: string;
  last_detected_color: BottleColor | null;
  counts: Record<BottleColor, number>;
  belt_running: boolean;
  belt_speed_hz: number;
  belt_direction: number;
  gates: Record<BottleColor, number>;
  edge_supported?: boolean;
  edge_online?: boolean;
  edge_dashboard_url?: string | null;
  config: AutomationConfig;
}
