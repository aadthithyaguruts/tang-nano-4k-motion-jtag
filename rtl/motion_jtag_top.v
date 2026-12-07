module motion_jtag_top (
    input  wire clk,
    input  wire rst_n,
    input  wire btn_s2,
    output wire led
);
    reg [7:0] por_cnt = 8'd0;
    always @(posedge clk) begin
        if (por_cnt != 8'hFF) por_cnt <= por_cnt + 8'd1;
    end
    wire sys_rst_n = (por_cnt == 8'hFF);

    wire jtag_tck, jtag_tdi, jtag_shift_cap, jtag_update, jtag_en_er1, jtag_tdo_er1;

    GW_JTAG u_jtag (
        .tck_pad_i              (1'b0),
        .tms_pad_i              (1'b0),
        .tdi_pad_i              (1'b0),
        .tdo_pad_o              (),
        .tck_o                  (jtag_tck),
        .tdi_o                  (jtag_tdi),
        .test_logic_reset_o     (),
        .run_test_idle_er1_o    (),
        .run_test_idle_er2_o    (),
        .shift_dr_capture_dr_o(jtag_shift_cap),
        .pause_dr_o             (),
        .update_dr_o            (jtag_update),
        .enable_er1_o           (jtag_en_er1),
        .enable_er2_o           (),
        .tdo_er1_i              (jtag_tdo_er1),
        .tdo_er2_i              (1'b0)
    );

    reg [63:0]  jtag_shift_reg, jtag_rx_latched;
    reg [5:0]   bit_cnt;
    reg         rx_req;
    wire [63:0] fpga_result_word;
    assign jtag_tdo_er1 = jtag_shift_reg[0];

    always @(posedge jtag_tck) begin
        if (jtag_en_er1) begin
            if (bit_cnt == 6'd0) begin
                jtag_shift_reg <= {jtag_tdi, fpga_result_word[63:1]};
                bit_cnt        <= 6'd1;
            end else if (bit_cnt == 6'd63) begin
                jtag_rx_latched <= {jtag_tdi, jtag_shift_reg[63:1]};
                jtag_shift_reg  <= fpga_result_word;
                bit_cnt         <= 6'd0;
                rx_req          <= ~rx_req;
            end else begin
                jtag_shift_reg <= {jtag_tdi, jtag_shift_reg[63:1]};
                bit_cnt        <= bit_cnt + 6'd1;
            end
        end else begin
            bit_cnt        <= 6'd0;
            jtag_shift_reg <= fpga_result_word;
        end
    end

    reg [2:0]  rx_req_sync;
    reg        cmd_valid;
    reg [63:0] cmd_word;

    always @(posedge clk) begin
        if (!sys_rst_n) begin
            rx_req_sync <= 3'b000;
            cmd_valid   <= 1'b0;
            cmd_word    <= 64'd0;
        end else begin
            rx_req_sync <= {rx_req_sync[1:0], rx_req};
            cmd_valid   <= 1'b0;
            if (rx_req_sync[2] != rx_req_sync[1]) begin
                cmd_word  <= jtag_rx_latched;
                cmd_valid <= 1'b1;
            end
        end
    end

    (* syn_ramstyle = "block_ram" *) reg [7:0] bg_ram [0:4095];
    reg [7:0] bg_dout;

    localparam [1:0] P_IDLE = 2'd0, P_READ = 2'd1, P_EVAL = 2'd2;
    reg [1:0]  pstate;
    reg [2:0]  unpack_idx;
    reg [47:0] pix_shift;
    reg [7:0]  cur_px;
    reg [11:0] pix_addr;
    reg [5:0]  x_pos, y_pos;
    reg [7:0]  diff_thresh;
    reg [11:0] area_thresh;
    reg        capture_ref_mode;
    reg        ref_ready, hit_d1, hit_d2;
    reg [11:0] motion_cnt;
    reg [5:0]  xmin, xmax, ymin, ymax;
    reg        alarm_latched;
    reg [11:0] motion_latched;
    reg [5:0]  xmin_latched, xmax_latched, ymin_latched, ymax_latched;
    reg [7:0]  frame_cnt;

    wire [1:0] opcode    = cmd_word[9:8];
    wire       magic_any = (cmd_word[7:0] == 8'hC3) || (cmd_word[7:0] == 8'hC2);

    wire [7:0] abs_diff = (cur_px > bg_dout) ? (cur_px - bg_dout) : (bg_dout - cur_px);
    wire       raw_hit  = ref_ready && (!capture_ref_mode) && (abs_diff > diff_thresh);
    wire       eroded   = raw_hit && hit_d1 && hit_d2 && (x_pos >= 6'd2);

    always @(posedge clk) begin
        if (!sys_rst_n) begin
            pstate <= P_IDLE; unpack_idx <= 3'd0; pix_shift <= 48'd0;
            cur_px <= 8'd0; bg_dout <= 8'd0; pix_addr <= 12'd0;
            x_pos <= 6'd0; y_pos <= 6'd0; diff_thresh <= 8'd28; area_thresh <= 12'd35;
            capture_ref_mode <= 1'b0; ref_ready <= 1'b0; hit_d1 <= 1'b0; hit_d2 <= 1'b0;
            motion_cnt <= 12'd0; xmin <= 6'd63; xmax <= 6'd0; ymin <= 6'd47; ymax <= 6'd0;
            alarm_latched <= 1'b0; motion_latched <= 12'd0;
            xmin_latched <= 6'd0; xmax_latched <= 6'd0; ymin_latched <= 6'd0; ymax_latched <= 6'd0;
            frame_cnt <= 8'd0;
        end else begin
            if (cmd_valid && magic_any) begin
                case (opcode)
                    2'b00: begin
                        diff_thresh      <= cmd_word[17:10];
                        area_thresh      <= cmd_word[29:18];
                        capture_ref_mode <= cmd_word[30];
                        if (cmd_word[30]) begin
                            ref_ready     <= 1'b0;
                            alarm_latched <= 1'b0;
                        end
                        pix_addr <= 12'd0; x_pos <= 6'd0; y_pos <= 6'd0;
                        motion_cnt <= 12'd0; xmin <= 6'd63; xmax <= 6'd0; ymin <= 6'd47; ymax <= 6'd0;
                        hit_d1 <= 1'b0; hit_d2 <= 1'b0; pstate <= P_IDLE;
                    end
                    2'b01: begin
                        pix_shift  <= cmd_word[57:10];
                        unpack_idx <= 3'd0;
                        pstate     <= P_READ;
                    end
                    2'b10: begin
                        if (capture_ref_mode) begin
                            ref_ready      <= 1'b1;
                            alarm_latched  <= 1'b0;
                            motion_latched <= 12'd0;
                        end else begin
                            alarm_latched  <= ref_ready && (motion_cnt >= area_thresh);
                            motion_latched <= motion_cnt;
                            xmin_latched   <= xmin; xmax_latched <= xmax;
                            ymin_latched   <= ymin; ymax_latched <= ymax;
                        end
                        frame_cnt <= frame_cnt + 8'd1;
                        pstate    <= P_IDLE;
                    end
                    default: pstate <= P_IDLE;
                endcase
            end else begin
                case (pstate)
                    P_READ: begin
                        cur_px  <= pix_shift[7:0];
                        bg_dout <= bg_ram[pix_addr];
                        pstate  <= P_EVAL;
                    end
                    P_EVAL: begin
                        if (capture_ref_mode) begin
                            bg_ram[pix_addr] <= cur_px;
                        end else begin
                            if (eroded) begin
                                motion_cnt <= motion_cnt + 12'd1;
                                if (x_pos < xmin) xmin <= x_pos;
                                if (x_pos > xmax) xmax <= x_pos;
                                if (y_pos < ymin) ymin <= y_pos;
                                if (y_pos > ymax) ymax <= y_pos;
                            end
                            hit_d2 <= hit_d1;
                            hit_d1 <= raw_hit;
                        end
                        pix_addr <= pix_addr + 12'd1;
                        if (x_pos == 6'd63) begin
                            x_pos  <= 6'd0;
                            y_pos  <= y_pos + 6'd1;
                            hit_d1 <= 1'b0;
                            hit_d2 <= 1'b0;
                        end else begin
                            x_pos <= x_pos + 6'd1;
                        end
                        pix_shift <= {8'd0, pix_shift[47:8]};
                        if (unpack_idx == 3'd5) pstate <= P_IDLE;
                        else begin
                            unpack_idx <= unpack_idx + 3'd1;
                            pstate     <= P_READ;
                        end
                    end
                    default: pstate <= P_IDLE;
                endcase
            end
        end
    end

    assign led = ~alarm_latched;
    assign fpga_result_word = {
        10'd0, frame_cnt, ymax_latched, ymin_latched,
        xmax_latched, xmin_latched, motion_latched, ref_ready, alarm_latched, 8'h3C
    };
endmodule
