import {
  Box,
  Table,
  TableBody,
  TableCell,
  TableFooter,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';

import type { Order } from '../redux/orderTypes';
import { formatMoney } from '../utils/format';

export default function OrderLinesTable({ order }: { order: Order }) {
  return (
    <Table size="small">
      <TableHead>
        <TableRow>
          <TableCell sx={{ pl: 3 }}>Product</TableCell>
          <TableCell align="right">Qty</TableCell>
          <TableCell align="right">Unit price</TableCell>
          <TableCell align="right" sx={{ pr: 3 }}>
            Total
          </TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {order.lines.map((l) => (
          <TableRow key={l.product_id}>
            <TableCell sx={{ pl: 3, py: 1.25 }}>
              <Typography sx={{ fontWeight: 600, fontSize: 14.5 }}>{l.name}</Typography>
              <Typography sx={{ fontSize: 12, color: 'text.secondary' }}>
                {l.sku} · {l.category}
              </Typography>
            </TableCell>
            <TableCell align="right" sx={{ fontWeight: 650 }}>
              {l.quantity}
            </TableCell>
            <TableCell align="right">{formatMoney(l.unit_price)}</TableCell>
            <TableCell align="right" sx={{ pr: 3, fontVariantNumeric: 'tabular-nums' }}>
              {formatMoney(l.line_amount)}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
      <TableFooter>
        <TableRow>
          <TableCell sx={{ pl: 3, borderBottom: 'none' }}>
            <Typography sx={{ fontWeight: 650 }}>{order.lines.length} lines</Typography>
          </TableCell>
          <TableCell align="right" sx={{ borderBottom: 'none', fontWeight: 700, fontSize: 15 }}>
            {order.total_quantity}
          </TableCell>
          <TableCell sx={{ borderBottom: 'none' }} />
          <TableCell align="right" sx={{ pr: 3, borderBottom: 'none' }}>
            <Box component="span" sx={{ fontWeight: 800, fontSize: 17, color: 'text.primary' }}>
              {formatMoney(order.total_amount)}
            </Box>
          </TableCell>
        </TableRow>
      </TableFooter>
    </Table>
  );
}
